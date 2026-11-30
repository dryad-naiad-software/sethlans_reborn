# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Daemon thread that emits UDP multicast discovery announcements.

The broadcaster runs exactly once per Python process.  It is started
and stopped from the launcher-side ``broadcaster_supervisor`` module
— NOT from the Django process.  Hosting the broadcaster in the
launcher lets it live with process lifecycle rather than the WSGI
server, cleans up on launcher ``SIGTERM``, and keeps it from running
in the ``--dev`` watchdog parent process.

See spec FR-1 through FR-7 for the lifecycle contract.
"""

import json
import logging
import socket
import struct
import threading

logger = logging.getLogger(__name__)

MULTICAST_GROUP = "239.150.74.50"
MULTICAST_PORT = 8082
INTERVAL_SECONDS = 3.0
PROTOCOL_VERSION = 1

# Granularity of the stop-event polling inside the sleep loop — small
# enough that ``join(timeout=5.0)`` from the lifespan ``on_shutdown`` hook
# always observes the stop in time, large enough that the broadcaster
# spends negligible CPU between ticks.
_STOP_POLL_INTERVAL = 0.5


class MulticastBroadcaster(threading.Thread):
    """Daemon thread that periodically emits discovery announcements."""

    def __init__(
        self,
        manager_id: str,
        name: str,
        host: str,
        ip: str,
        port: int,
        version: str,
    ):
        super().__init__(daemon=True, name="MulticastBroadcaster")
        self._stop_event = threading.Event()
        self._interface_ip = ip or "0.0.0.0"
        self._fields = dict(
            manager_id=manager_id,
            name=name,
            ip=self._interface_ip,
            port=int(port),
            version=version,
        )
        # Construction never makes a name lookup (#344): the launcher
        # builds and starts the broadcaster while holding its
        # supervisor lock. A known host gives the payload now; an empty
        # host is resolved once (NF-4) on the thread, in ``run()``.
        self._payload = (
            self._build_payload(host=host, **self._fields) if host else None
        )

    @staticmethod
    def _resolve_host() -> str:
        """Return this machine's name for an announcement with no host.

        ``socket.getfqdn`` is a reverse DNS lookup with no timeout (tens
        of seconds on some macOS machines), so only the broadcaster
        thread calls this. On a lookup error, the plain host name, or
        ``""`` when that fails too.
        """
        # Any exception, not just OSError: getfqdn swallows OSError
        # itself but raises UnicodeError (a ValueError) for a name label
        # over 63 characters, which Linux allows. Left uncaught it would
        # end the thread silently and stop discovery (#344).
        try:
            return socket.getfqdn()
        except Exception:
            logger.warning(
                "Host name lookup failed; announcing the plain host name",
                exc_info=True,
            )
        try:
            return socket.gethostname()
        except OSError:
            return ""

    @staticmethod
    def _build_payload(
        manager_id: str,
        name: str,
        host: str,
        ip: str,
        port: int,
        version: str,
    ) -> bytes:
        """Return the encoded announcement payload.

        ``name`` is truncated to 64 characters to keep the payload well
        under the default Ethernet MTU.
        """
        obj = {
            "v": PROTOCOL_VERSION,
            "manager_id": manager_id,
            "name": (name or "Sethlans Manager")[:64],
            "host": host,
            "ip": ip,
            "port": int(port),
            "version": version or "0.0.0",
        }
        return json.dumps(obj, separators=(",", ":")).encode("utf-8")

    def run(self) -> None:
        if self._payload is None:
            # The one lookup (NF-4, #344). ``stop()`` cannot interrupt
            # it; a stop during the lookup is seen just below, before
            # any socket or announcement.
            self._payload = self._build_payload(
                host=self._resolve_host(), **self._fields,
            )
        if self._stop_event.is_set():
            return
        sock = socket.socket(
            socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP,
        )
        try:
            try:
                sock.setsockopt(
                    socket.IPPROTO_IP,
                    socket.IP_MULTICAST_TTL,
                    struct.pack("b", 1),
                )
                sock.setsockopt(
                    socket.IPPROTO_IP,
                    socket.IP_MULTICAST_LOOP,
                    1,
                )
            except OSError as exc:
                logger.error(
                    "Multicast broadcaster setsockopt failed: %s — "
                    "discovery disabled", exc,
                )
                return

            interface = self._set_interface(sock)
            logger.info(
                "Broadcasting on %s:%d via interface %s every %.1fs",
                MULTICAST_GROUP, MULTICAST_PORT,
                interface, INTERVAL_SECONDS,
            )
            self._run_loop(sock)
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def _set_interface(self, sock: socket.socket) -> str:
        """Send on the announced address's interface; return the interface used.

        When the OS refuses that interface (an address that is not on
        this machine, such as an ``advertised_ip`` behind NAT, or an
        interface that went down), the announcement goes out on the
        OS's default multicast interface instead, with a WARNING, rather
        than stopping discovery (#389). The announced ``ip`` is unchanged.
        """
        default = "default (chosen by the OS)"
        if not self._interface_ip or self._interface_ip == "0.0.0.0":
            return default
        try:
            sock.setsockopt(
                socket.IPPROTO_IP,
                socket.IP_MULTICAST_IF,
                socket.inet_aton(self._interface_ip),
            )
        except OSError as exc:
            logger.warning(
                "Multicast interface %s refused: %s — sending discovery "
                "announcements on the default interface instead; they "
                "still announce %s", self._interface_ip, exc,
                self._interface_ip,
            )
            return default
        return self._interface_ip

    def _run_loop(self, sock: socket.socket) -> None:
        """Emit ``_payload`` every ``INTERVAL_SECONDS`` until stopped.

        The stop event is polled every ``_STOP_POLL_INTERVAL`` seconds so
        shutdown completes well under the 5-second budget in AC-4.
        """
        failing = False
        while not self._stop_event.is_set():
            failing = self._send_once(sock, failing)

            # Wait out the interval in short chunks, exiting early if
            # the stop event fires.
            remaining = INTERVAL_SECONDS
            while remaining > 0 and not self._stop_event.is_set():
                slice_ = min(_STOP_POLL_INTERVAL, remaining)
                if self._stop_event.wait(slice_):
                    break
                remaining -= slice_

    def _send_once(self, sock: socket.socket, failing: bool) -> bool:
        """Send one announcement; return whether sends are failing now.

        The first failure of a run of failures is a WARNING and the rest
        DEBUG (an offline machine would otherwise log every 3 s); the
        first success after them is one INFO.
        """
        try:
            sock.sendto(self._payload, (MULTICAST_GROUP, MULTICAST_PORT))
        except OSError as exc:
            if failing:
                logger.debug("Multicast send failed again: %s", exc)
            else:
                logger.warning(
                    "Multicast send failed: %s — retrying every %.1fs; "
                    "further failures are logged at DEBUG", exc,
                    INTERVAL_SECONDS,
                )
            return True
        if failing:
            logger.info("Multicast sends are working again")
        return False

    def stop(self) -> None:
        """Signal the loop to exit on its next stop-event check."""
        self._stop_event.set()

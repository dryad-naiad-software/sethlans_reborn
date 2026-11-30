# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Issue #389: the broadcaster's multicast interface (``IP_MULTICAST_IF``).

The announced address's interface is used when the OS accepts it. When
the OS refuses it (``WinError 10049`` for an address not on a usable
interface), announcements go out on the default interface with a
WARNING instead of discovery being turned off. A TTL or LOOP failure
still turns discovery off (``test_multicast_broadcaster.py``).
"""
import json
import socket

from workers import multicast_broadcaster as mb


def _broadcaster(ip):
    return mb.MulticastBroadcaster(
        manager_id="00000000-0000-0000-0000-000000000001", name="Test Manager",
        host="testhost.example", ip=ip, port=8080, version="0.1.0",
    )


def _fake_socket_class(holder, refuse_interface):
    class FakeSocket:
        def __init__(self, *_a, **_kw):
            self.options = []
            self.sent = []
            holder["socket"] = self

        def setsockopt(self, level, option, value):
            if option == socket.IP_MULTICAST_IF and refuse_interface:
                raise OSError(10049, "The requested address is not valid in its context")
            self.options.append((level, option, value))

        def sendto(self, payload, address):
            self.sent.append((payload, address))
            holder["broadcaster"].stop()

        def close(self):
            pass

    return FakeSocket


def _run(mocker, ip, refuse_interface):
    holder = {}
    mocker.patch("workers.multicast_broadcaster.socket.socket", _fake_socket_class(holder, refuse_interface))
    broadcaster = _broadcaster(ip)
    holder["broadcaster"] = broadcaster
    broadcaster.start()
    broadcaster.join(timeout=5.0)
    assert not broadcaster.is_alive()
    return holder["socket"]


def test_refused_interface_falls_back_to_default_and_keeps_announcing(mocker):
    warning = mocker.patch.object(mb.logger, "warning")
    error = mocker.patch.object(mb.logger, "error")
    sock = _run(mocker, "169.254.10.20", refuse_interface=True)
    assert len(sock.sent) == 1
    payload, address = sock.sent[0]
    assert address == (mb.MULTICAST_GROUP, mb.MULTICAST_PORT)
    assert json.loads(payload)["ip"] == "169.254.10.20"
    assert not any(option == socket.IP_MULTICAST_IF for _l, option, _v in sock.options)
    error.assert_not_called()
    warning.assert_called_once()
    assert "default interface" in warning.call_args[0][0]


def test_accepted_interface_is_set(mocker):
    warning = mocker.patch.object(mb.logger, "warning")
    sock = _run(mocker, "192.0.2.10", refuse_interface=False)
    assert (socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton("192.0.2.10")) in sock.options
    assert len(sock.sent) == 1
    warning.assert_not_called()


def test_no_address_uses_default_interface_quietly(mocker):
    warning = mocker.patch.object(mb.logger, "warning")
    sock = _run(mocker, "0.0.0.0", refuse_interface=False)
    assert not any(option == socket.IP_MULTICAST_IF for _l, option, _v in sock.options)
    assert len(sock.sent) == 1
    warning.assert_not_called()


def test_failing_sends_warn_once_then_debug_then_info_on_recovery(mocker):
    """An offline machine: one WARNING, then DEBUG every 3 s, one INFO when sends work again."""
    class FlakySocket:
        def __init__(self, outcomes):
            self.outcomes = list(outcomes)

        def sendto(self, _payload, _address):
            if self.outcomes.pop(0):
                raise OSError(10051, "network is unreachable")

    logs = {level: mocker.patch.object(mb.logger, level) for level in ("warning", "debug", "info")}
    broadcaster = _broadcaster("192.0.2.10")
    sock = FlakySocket([True, True, True, False, False])
    failing = False
    for _ in range(5):
        failing = broadcaster._send_once(sock, failing)
    assert failing is False
    assert logs["warning"].call_count == 1
    assert logs["debug"].call_count == 2
    assert logs["info"].call_count == 1
    assert "working again" in logs["info"].call_args[0][0]

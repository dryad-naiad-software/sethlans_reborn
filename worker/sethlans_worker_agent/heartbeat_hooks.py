# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What ``system_monitor`` adds to a heartbeat and reads from its answer, besides its own (BM-3).

One place for the parts that each live in their own module, so ``system_monitor`` has one call at each
heartbeat site: the worker's identity (``identity.heartbeat``) and the benchmark (``benchmark.heartbeat``).
"""
from sethlans_worker_agent.benchmark import heartbeat as benchmark_heartbeat
from sethlans_worker_agent.identity import heartbeat as identity_heartbeat


def add_to(payload: dict, registration: bool = False) -> None:
    """Add the identity's and the benchmark's fields to ``payload``; neither raises."""
    identity_heartbeat.add_to(payload, registration=registration)
    benchmark_heartbeat.add_to(payload, registration)


def handle_answer(answer) -> None:
    """Read the identity's and the benchmark's parts of the manager's answer."""
    identity_heartbeat.handle_answer(answer)
    benchmark_heartbeat.handle_answer(answer)

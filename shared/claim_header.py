# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The header that names the claim a worker's write speaks for (issue #224).

The manager counts the claims of a job and answers the count in the claim
response (``claim_generation``); the worker sends it back with every write
for that job, so a late write from an earlier claim is refused.
"""

CLAIM_GENERATION_HEADER = 'X-Sethlans-Claim-Generation'

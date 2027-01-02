# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A plain name for a browser, such as "Firefox on Windows", for the list of remembered computers.
"""
UNKNOWN = 'A browser'

# The first match wins: most browsers also name the one they are built on, and a phone its relatives.
_BROWSERS = (
    (('Edg/', 'EdgA/', 'EdgiOS/'), 'Edge'),
    (('OPR/',), 'Opera'),
    (('SamsungBrowser/',), 'Samsung Internet'),
    (('Firefox/', 'FxiOS/'), 'Firefox'),
    (('Chrome/', 'CriOS/'), 'Chrome'),
    (('Safari/',), 'Safari'),
)
_SYSTEMS = (
    ('iPhone', 'iPhone'), ('iPad', 'iPad'), ('Android', 'Android'), ('Windows', 'Windows'),
    ('Macintosh', 'macOS'), ('CrOS', 'ChromeOS'), ('Linux', 'Linux'),
)


def browser_name(user_agent: str) -> str:
    """The name for a ``User-Agent``; nothing of the header itself is kept."""
    browser = next((name for marks, name in _BROWSERS if any(mark in user_agent for mark in marks)), None)
    if browser is None:
        return UNKNOWN
    system = next((name for mark, name in _SYSTEMS if mark in user_agent), None)
    return f'{browser} on {system}' if system else browser

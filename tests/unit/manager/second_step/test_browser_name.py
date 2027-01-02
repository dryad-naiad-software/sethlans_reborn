# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The name a remembered computer gets in the list."""
import pytest

from workers.services.second_step.browser_name import browser_name

CHROME = 'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0'


@pytest.mark.parametrize('user_agent, name', [
    ('Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0', 'Firefox on Windows'),
    (f'Mozilla/5.0 (X11; Linux x86_64) {CHROME} Safari/537.36', 'Chrome on Linux'),
    (f'Mozilla/5.0 (Windows NT 10.0; Win64; x64) {CHROME} Safari/537.36 Edg/140.0.0.0', 'Edge on Windows'),
    (f'Mozilla/5.0 (Linux; Android 10; K) {CHROME} Mobile Safari/537.36', 'Chrome on Android'),
    ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 '
     'Safari/605.1.15', 'Safari on macOS'),
    ('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 '
     'Mobile/15E148 Safari/604.1', 'Safari on iPhone'),
    ('Firefox/140.0', 'Firefox'),
    ('<b>something else</b> Windows', 'A browser'),
    ('', 'A browser'),
], ids=['firefox', 'chrome', 'edge', 'android', 'mac', 'iphone', 'no-system', 'unknown', 'missing'])
def test_a_browser_gets_a_plain_name(user_agent, name):
    """Most browsers also name others, so the order counts; nothing of an unknown header is kept."""
    assert browser_name(user_agent) == name

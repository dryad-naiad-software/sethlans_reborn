# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The one masking of logs and program output: no secret, account name or share host gets through (#889)."""
import time

import pytest

from shared.log_masking import MASK, mask, readable

B = chr(92)


@pytest.mark.parametrize('text, masked', [
    ('password=hunter2 next', f'password={MASK} next'),
    ('{"api_token": "my secret, long", "frame": 3}', f'{{"api_token": "{MASK}", "frame": 3}}'),
    ('--password hunter2 --frames 1..9', f'--password {MASK} --frames 1..9'),
    ('Authorization: Bearer abc.def', f'Authorization: {MASK}'),
    ('token sbt_AbC-123x', f'token {MASK}'),
    ('sent ' + '0a' * 20, f'sent {MASK}'),
    ('key K7Q2-M9XT-4HBN-WZ3R', f'key {MASK}'),
    ('pairing code: AB12-WXYZ', f'pairing code: {MASK}'),
    ('-----BEGIN PRIVATE KEY-----\nMII\n-----END PRIVATE KEY-----', MASK),
    ('rclone --sftp-pass hunter2 copy', f'rclone --sftp-pass {MASK} copy'),
    ('RCLONE_CONFIG_NAS_PASS=hunter2 MYSQL_PWD=hunter2', f'RCLONE_CONFIG_NAS_PASS={MASK} MYSQL_PWD={MASK}'),
    (':sftp,user=ann,pass=hunter2:/a', f':sftp,user=ann,pass={MASK}'),
    ('GET /a?X-Amz-Signature=0a1b&x=1 X-Setup-Session: abc', f'GET /a?X-Amz-Signature={MASK}&x=1 X-Setup-Session: {MASK}'),
], ids=['name', 'json', 'option', 'header', 'client-token', 'worker-token', 'enrollment-key', 'code', 'private-key',
        'rclone-option', 'rclone-env', 'rclone-remote', 'request'])
def test_tokens_keys_passwords_and_codes_are_masked(text, masked):
    """#889: a log an admin copies into a mail holds nothing that opens the farm."""
    assert mask(text) == masked
    assert mask(masked) == masked


@pytest.mark.parametrize('text, masked', [
    (f'C:{B}Users{B}John Smith{B}a.blend', f'C:{B}Users{B}{MASK}{B}a.blend'),
    (f"'C:{B * 2}Users{B * 2}john{B * 2}a.blend'", f"'C:{B * 2}Users{B * 2}{MASK}{B * 2}a.blend'"),
    ('/Users/ann/a.blend and /home/bob: not found', f'/Users/{MASK}/a.blend and /home/{MASK}: not found'),
    (f'{B * 2}nas01{B}films{B}a.zip', f'{B * 2}{MASK}{B}films{B}a.zip'),
    ('smb://ann:pw@nas01/films', f'smb://{MASK}/films'),
    ('https://ann:pw@farm.example:8080/a', f'https://{MASK}/a'),
    ('s3://AKIA12345:sec/ret+x@bucket/a', f's3://{MASK}/a'),
    ('//../../home/ann/textures/wood.png', f'//../../home/{MASK}/textures/wood.png'),
    (f'//..{B}..{B}Users{B}John Smith{B}wood.png', f'//..{B}..{B}Users{B}{MASK}{B}wood.png'),
    ('/Volumes/Disk/Users/ann/a.png', f'/Volumes/Disk/Users/{MASK}/a.png'),
], ids=['windows', 'windows-repr', 'macos-linux', 'unc', 'smb', 'login-url',
        'password-with-slash', 'beside-the-scene', 'beside-the-scene-windows', 'mac-volume'])
def test_account_names_and_share_hosts_are_masked_and_the_rest_of_the_path_stays(text, masked):
    """#889: home folders of the three systems, UNC hosts and addresses with a login."""
    assert mask(text) == masked


@pytest.mark.parametrize('text', [
    'Fra:154 Mem:812.40M (Peak 1024.00M) | Time:00:03.12 | Sample 64/1024',
    'Error: Cannot read file "//textures/secret_door.png": No such file or directory',
    'Blender 5.2.1 (hash 0a1b2c3d4e5f built 2026-11-03), driver 32.0.15.7652, NVIDIA A100-SXM4',
    'Exception Code: EXCEPTION_ACCESS_VIOLATION at 0x00007FF6A1B2C3D4, module 0123456789ABCDEF',
    "SyntaxError: unexpected token '('",
    'invalid token: ConnectionRefusedError',
    'render pass: Combined',
    'https://farm.example:8080/a@2x.png',
    'TypeError: expected signature: (self, context)',
    f'Saved: D:{B}renders{B}Users.png and C:{B}Users{B}Public{B}frame_0154.exr',
], ids=['progress', 'missing-file', 'versions', 'crash', 'syntax', 'reason', 'render-pass', 'port-and-file',
        'signature', 'paths'])
def test_what_an_admin_needs_stays_readable(text):
    """#889: file names, frame numbers, Blender's messages, versions and addresses of a crash."""
    assert mask(text) == text


@pytest.mark.parametrize('piece', [
    'token=', '"password="', 'password="' + B, '-token ', 'Token a', '://a@', f' {B * 2}a', f'C:{B}Users{B}a', '/home/',
    'ABCD-', '-----BEGIN PRIVATE KEY-----', 'code: ', 'enrollment ', 'config_', '://a:b/', '/Volumes/a', '..', 'a', B, ' ',
], ids=lambda piece: f'{piece!r}'.replace('\\', 'b'))
def test_hostile_text_of_64_kb_is_masked_at_once(piece):
    """#889: the text comes from a scene; no pattern may take more than linear time (it takes some milliseconds)."""
    text = (piece * (65536 // len(piece) + 1))[:65536] + 'Error'
    started = time.process_time()
    mask(text)
    assert time.process_time() - started < 0.4


def test_a_masked_home_folder_is_not_masked_again():
    """#889: a reason is masked twice; the second time must not take the words after the account name."""
    assert mask('/home/[redacted]; failed in /tmp/x') == '/home/[redacted]; failed in /tmp/x'


def test_colour_codes_go_and_what_cannot_be_seen_is_written_out():
    """#889: a name in a scene may not reorder what is read, steer a terminal, or split a password from its name."""
    esc, override = chr(27), chr(0x202e)
    assert mask(readable(f'{esc}[31mpassword{esc}[0m=hunter2')) == f'password={MASK}'
    assert readable(f'a{override}b{esc}c{chr(7)}\td\r\n') == f'a{B}u202eb{B}x1bc{B}x07\td\r\n'

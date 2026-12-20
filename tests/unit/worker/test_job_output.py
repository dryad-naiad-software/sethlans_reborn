# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#245 (-F name for Targa) and #248 (a job's own output folder)."""
import os

import pytest

from sethlans_worker_agent import blender_executor, job_output, job_report
from sethlans_worker_agent.format_utils import FORMAT_EXTENSIONS, cli_format_name


@pytest.fixture()
def out_dir(mocker, tmp_path):
    mocker.patch('sethlans_worker_agent.config.WORKER_OUTPUT_DIR', str(tmp_path))
    return tmp_path


def test_targa_goes_to_the_command_line_as_tga():
    """#245: ``-F`` takes TGA for the property value TARGA; the other offered formats are unchanged."""
    command = blender_executor._command({'id': 1}, 'blender', 'a.blend', None, 's.py', 'o_####.tga',
                                        cli_format_name('TARGA'))
    assert command[command.index('-F') + 1] == 'TGA'
    others = [f for f in FORMAT_EXTENSIONS if f != 'TARGA']
    assert [cli_format_name(f) for f in others] == others


def test_two_jobs_with_one_pattern_get_different_files(out_dir):
    """#248: the same pattern resolves inside each job's own folder."""
    a = job_output.resolve_output_pattern('//render/####.png', 1)
    b = job_output.resolve_output_pattern('//render/####.png', 2)
    assert a != b
    assert os.path.dirname(a) == str(out_dir / '1' / 'render')


@pytest.mark.parametrize('pattern', ['', '//', '../..', 'C:\\..', 'a\x00b_####.png'])
def test_an_empty_pattern_is_refused(out_dir, pattern):
    """#248: nothing left after cleaning is refused."""
    with pytest.raises(ValueError):
        job_output.resolve_output_pattern(pattern, 3)


@pytest.mark.parametrize('pattern', [
    '//../renders/f_####.png', '../../renders/f_####.png', 'a/../../renders/f_####.png',
    'C:\\..\\renders\\f_####.png', '\\\\host\\share\\..\\..\\..\\renders\\f_####.png',
    '//host/share/../../../renders/f_####.png',
])
def test_climbing_parts_are_dropped_inside_the_job_folder(out_dir, pattern):
    """#248: ``..`` cannot climb out; the rest of the pattern is kept under the job's folder."""
    assert job_output.resolve_output_pattern(pattern, 3) == str(out_dir / '3' / 'renders' / 'f_####.png')


@pytest.mark.parametrize('pattern', ['\\\\host\\share\\x.png', '//host/share/x.png'])
def test_a_unc_start_stays_inside_the_job_folder(out_dir, pattern):
    """#248: a UNC start is read as plain parts of the job's folder."""
    resolved = job_output.resolve_output_pattern(pattern, 3)
    assert resolved == str(out_dir / '3' / 'host' / 'share' / 'x####.png')


@pytest.mark.parametrize('name, frame, expected', [
    ('f_#.png', 7, 'f_7.png'), ('f_######.png', 7, 'f_000007.png'), ('f_####.png', 7, 'f_0007.png'),
    ('a#b_##.png', 7, 'a#b_07.png'),
])
def test_frame_path_pads_the_last_run_to_its_own_length(name, frame, expected):
    """#248: the name on disk follows Blender's own padding rule."""
    assert job_output.frame_path(os.path.join('d', name), frame) == os.path.join('d', expected)


def test_a_name_without_hashes_gets_four_before_the_extension(out_dir):
    """#248: ``####`` is placed by us, so the name on disk is known."""
    resolved = job_output.resolve_output_pattern('//render/final.png', 3)
    assert resolved == str(out_dir / '3' / 'render' / 'final####.png')
    assert job_output.frame_path(resolved, 12) == str(out_dir / '3' / 'render' / 'final0012.png')


@pytest.mark.parametrize('pattern', ['/abs/x.png', 'C:/abs/x.png', 'C:\\abs\\x.png', '//x.png'])
def test_absolute_patterns_stay_inside_the_job_folder(out_dir, pattern):
    """#248: leading slashes and drive letters are stripped, not followed."""
    resolved = job_output.resolve_output_pattern(pattern, 3)
    assert os.path.commonpath([resolved, str(out_dir / '3')]) == str(out_dir / '3')


def test_remove_deletes_only_the_jobs_own_folder(out_dir):
    """#248: a stop or an upload cleans up job 3's folder and nothing else."""
    for name in ('3', '4'):
        (out_dir / name).mkdir()
        (out_dir / name / 'f.png').write_bytes(b'x')
    job_output.remove_job_output_dir(3)
    job_output.remove_job_output_dir('../4')
    assert not (out_dir / '3').exists() and (out_dir / '4' / 'f.png').exists()


def test_the_folder_is_removed_after_the_upload(out_dir, mocker):
    """#248: a successful upload deletes the job's folder, not the sibling job's."""
    mocker.patch('sethlans_worker_agent.api_handler.upload_render_output', return_value=True)
    for name in ('5', '6'):
        (out_dir / name).mkdir()
        (out_dir / name / 'f.png').write_bytes(b'x')
    status, _error = job_report._finalize(True, False, 5, str(out_dir / '5' / 'f.png'))
    assert status == 'DONE' and not (out_dir / '5').exists() and (out_dir / '6' / 'f.png').exists()


def test_a_multi_frame_job_keeps_its_folder(out_dir):
    """#248: a multi-frame job (no single output path) reports DONE and keeps its frames."""
    (out_dir / '5').mkdir()
    (out_dir / '5' / 'f_0001.png').write_bytes(b'x')
    status, _error = job_report._finalize(True, False, 5, None)
    assert status == 'DONE' and (out_dir / '5' / 'f_0001.png').exists()


def test_a_failed_upload_keeps_the_file(out_dir, mocker):
    """#248: when the upload fails the file stays (the error message says so)."""
    mocker.patch('sethlans_worker_agent.api_handler.upload_render_output', return_value=False)
    (out_dir / '5' / 'render').mkdir(parents=True)
    (out_dir / '5' / 'render' / 'f.png').write_bytes(b'x')
    status, error = job_report._finalize(True, False, 5, str(out_dir / '5' / 'render' / 'f.png'))
    assert status == 'ERROR' and (out_dir / '5' / 'render' / 'f.png').exists()
    assert '5/render/f.png' in error

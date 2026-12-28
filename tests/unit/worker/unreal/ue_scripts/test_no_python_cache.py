# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#797: a job leaves no Python cache file in the Unreal Engine install.

Unreal starts its Python isolated, so ``PYTHONDONTWRITEBYTECODE`` is not read there. Every script Unreal is
started with switches the cache files off itself, before its first other import. The scripts are read from the
folder, so one added later is checked too.
"""
import ast
import subprocess
import sys

import pytest

from sethlans_worker_agent.unreal_executor import job_dir

SCRIPTS = {path.stem: path for path in sorted(job_dir.SCRIPTS_SOURCE.glob('*.py'))}
TREES = {name: ast.parse(path.read_text(encoding='utf-8')) for name, path in SCRIPTS.items()}


def _named_by(name):
    """The scripts that name script ``name`` as a text of its own: the ones that load it by file path."""
    return {other for other, tree in TREES.items() if other != name
            for node in ast.walk(tree) if isinstance(node, ast.Constant) and node.value == name}


ENTRY_SCRIPTS = [name for name in SCRIPTS if not _named_by(name)]


def test_the_scripts_unreal_is_started_with_are_found_797():
    started = {job_dir.PREP_SCRIPT, job_dir.WARMUP_SCRIPT, job_dir.EXPORT_SCRIPT}
    assert started <= {f'{name}.py' for name in ENTRY_SCRIPTS}


@pytest.mark.parametrize('name', ENTRY_SCRIPTS)
def test_cache_files_are_off_before_the_first_other_import_797(name):
    first = [ast.unparse(node) for node in TREES[name].body[1:3]]  # after the docstring
    assert first == ['import sys', 'sys.dont_write_bytecode = True']


@pytest.mark.parametrize('name', ENTRY_SCRIPTS)
def test_a_module_loaded_by_the_script_leaves_no_cache_file_797(name, tmp_path):
    """The real script in an isolated Python: ``unreal`` loads one more module and ends the script there."""
    (tmp_path / 'unreal.py').write_text('import loaded_late\nraise SystemExit(7)\n', encoding='utf-8')
    (tmp_path / 'loaded_late.py').write_text('', encoding='utf-8')
    code = 'import runpy, sys; sys.path.insert(0, sys.argv[1]); runpy.run_path(sys.argv[2], run_name="__main__")'
    done = subprocess.run([sys.executable, '-I', '-c', code, str(tmp_path), str(SCRIPTS[name])],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 7, done.stderr
    assert not list(tmp_path.rglob('*.pyc'))

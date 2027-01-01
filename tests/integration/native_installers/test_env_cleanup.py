# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Blender gets the cleaned environment and the scene's folder.

``blender_run.py`` (render) and ``blender_thumbnail.py`` must pass
``env_cleanup.clean_env_for_blender()`` and the folder of the ``.blend``
to ``subprocess.Popen``. What the function removes is in its unit tests.
"""

from sethlans_worker_agent.env_cleanup import clean_env_for_blender


def test_blend_file_path_arg_accepted(monkeypatch):
    """The callers pass the ``.blend`` path; a packaged worker takes it too."""
    monkeypatch.setattr('sethlans_worker_agent.env_cleanup._is_frozen', lambda: True)
    assert isinstance(clean_env_for_blender('/some/file.blend'), dict)


class TestExecutorUsesEnvCleanup:
    """The render's and the thumbnail's Popen pass env and cwd.

    The render's Popen moved from blender_executor.py to blender_run.py
    (Blender scenes SC-WK-4 split); ``blend_path`` there is the job's
    work-copy ``.blend`` (SC-WK-9), so cwd is the folder holding it and
    relative ``//`` paths resolve inside the work copy.
    """

    def test_executor_popen_kwargs_include_env_key(self):
        """blender_run.py's Popen kwargs include 'env'."""
        import sethlans_worker_agent.blender_run as mod
        with open(mod.__file__) as f:
            source = f.read()
        assert '"env": env_cleanup.clean_env_for_blender(blend_path)' in source

    def test_executor_popen_kwargs_include_cwd(self):
        """blender_run.py's Popen kwargs include 'cwd' (the work copy's .blend folder)."""
        import sethlans_worker_agent.blender_run as mod
        with open(mod.__file__) as f:
            source = f.read()
        assert '"cwd": os.path.dirname(blend_path)' in source

    def test_thumbnail_popen_kwargs_include_env_key(self):
        """blender_thumbnail.py's Popen kwargs include 'env'."""
        import sethlans_worker_agent.blender_thumbnail as mod
        with open(mod.__file__) as f:
            source = f.read()
        assert 'env_cleanup.clean_env_for_blender' in source
        assert '"env": env_cleanup.clean_env_for_blender' in source

    def test_thumbnail_popen_kwargs_include_cwd(self):
        """blender_thumbnail.py's Popen kwargs include 'cwd'."""
        import sethlans_worker_agent.blender_thumbnail as mod
        with open(mod.__file__) as f:
            source = f.read()
        assert '"cwd": os.path.dirname(blend_file_path)' in source

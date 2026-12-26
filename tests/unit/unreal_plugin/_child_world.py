# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A scripted manager client, a context and request values for the child's tests (tests 16 and 17). Not a test module."""
import dataclasses

PROJECT_ID = "11111111-2222-3333-4444-555555555555"
SHARE_ROOT = r"\\nas.example\sethlans"
BUILD = "5.8.4-58902052"
TOKEN = "sbt_" + "t" * 43


class FakeClient:
    """Stands in for ``UnrealClient``: records each call as ``(name, argument)``; ``fail[name]`` is a list of
    exceptions (or ``None`` to succeed) used by the successive calls of that name.  The manager's own side effect
    is kept: a successful submission sets the project's sound (UP-SND-4)."""

    def __init__(self, project_sound=True, root=SHARE_ROOT, asset_rows=()):
        self.log, self.fail = [], {}
        self.project_sound, self.root, self.asset_rows = project_sound, root, list(asset_rows)
        self.created = 0

    def _call(self, name, argument=None):
        self.log.append((name, argument))
        queue = self.fail.get(name)
        if queue:
            exc = queue.pop(0)
            if exc is not None:
                raise exc

    def names(self):
        return [name for name, _argument in self.log]

    def arguments(self, name):
        return [argument for each, argument in self.log if each == name]

    def row(self, name="My Project", pid=PROJECT_ID):
        return {'id': pid, 'name': name, 'engine_build': BUILD, 'unreal_sound': self.project_sound}

    def me(self):
        self._call('me')
        return {'token_id': 1, 'name': "pc", 'username': "artist", 'addon_version': "0.0.0"}

    def share_root(self):
        self._call('share_root')
        return self.root

    def projects(self):
        self._call('projects')
        return [self.row()]

    def create_project(self, body):
        self._call('create_project', body)
        return self.row(body['name'])

    def assets(self, project_id):
        self._call('assets', project_id)
        return list(self.asset_rows)

    def create_asset(self, fields):
        self._call('create_asset', dict(fields))
        return {'id': 41, **{key: value for key, value in dict(fields).items() if key != 'project'}}

    def create_submission(self, body):
        self._call('create_submission', body)
        self.created += 1
        self.project_sound = body['sound']
        return {'id': 100 + self.created, 'version': self.created, 'status': "DISCOVERING"}


@dataclasses.dataclass
class Setup:
    """What a send test needs: a context, the plugin's modules, the fake client and the folders."""

    plugin: object
    ctx: object
    client: FakeClient
    project: object
    share: object
    store: object

    def values(self, **changes):
        jobs = changes.pop('jobs', None) or [job_dict(0)]
        base = {'project_mode': "new", 'project_name': "My Project", 'project_id': "", 'engine_build': BUILD,
                'archive_mode': "zip", 'existing_zip': "", 'share_folder': str(self.share),
                'upload_folder': "sethlans-uploads", 'open_stem': "Shot", 'plugin_roots': [], 'jobs': jobs}
        return {**base, **changes}

    def send(self, **changes):
        return self.plugin.core("send").run_send(self.ctx, self.values(**changes))


def job_dict(index, mode="preset", audio=True, **changes):
    base = {'index': index, 'name': f"Cine{index}", 'enabled': True, 'map_path': "/Game/Maps/Main.Main",
            'sequence_path': f"/Game/Seq/S{index}.S{index}", 'config_mode': mode, 'preset_path': "/Game/Presets/P.P",
            'has_audio_output': audio, 'graph_problem': ""}
    return {**base, **changes}

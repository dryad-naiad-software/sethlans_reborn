# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Harnesses whose project is a real ``.uproject`` with settings, for the checks of a project's files (#755).

``ProjectHarness`` runs the fake engine on it: the fake's script lies beside
the ``.uproject``, and the copied interpreter is told to run that one before
it looks at the project (``sitecustomize``). Every command line is kept
(``starts``). ``NoEngineHarness`` has the engine's settings and no program, so
it works on every system as long as nothing is started.
"""
import json
from pathlib import Path

from tests.integration.worker.project_archive._helpers import local_resolver
from tests.integration.worker.unreal_executor._fake_ue import FAKE_UE_SCRIPT, make_fake_engine
from tests.integration.worker.unreal_executor._two_cards import TwoCardHarness
from tests.unit.worker.unreal.windows_values._projects import ENGINE_FILES, write

STARTER = '''import json, os, sys
argv = sys.orig_argv
if len(argv) > 1 and argv[1].endswith('.uproject'):
    with open({starts!r}, 'a', encoding='utf-8') as f:
        f.write(json.dumps(argv) + '\\n')
    script = os.path.join(os.path.dirname(argv[1]), 'fake_ue.py')
    sys.argv, code = argv[1:], 1
    try:
        with open(script, encoding='utf-8') as f:
            source = f.read()
        exec(compile(source, script, 'exec'), {{'__name__': '__main__', '__file__': script}})
        code = 0
    except SystemExit as exc:
        code = exc.code or 0
    finally:
        os._exit(code)
'''


class ProjectHarness(TwoCardHarness):
    engine_ini = ''     # the project's Config/DefaultEngine.ini
    descriptor = {'FileVersion': 3}

    def make_engine(self, root) -> Path:
        self.started = Path(root).parent / 'starts.txt'
        exe = make_fake_engine(root)
        packages = exe.parent / 'Lib' / 'site-packages'
        packages.mkdir(parents=True)
        (packages / 'sitecustomize.py').write_text(STARTER.format(starts=str(self.started)), encoding='utf-8')
        write(Path(root) / 'Engine', ENGINE_FILES)
        return exe

    def project_files(self, opts) -> dict:
        return {'Demo/Demo.uproject': json.dumps(self.descriptor).encode('utf-8'),
                'Demo/fake_ue.py': FAKE_UE_SCRIPT.encode('utf-8'), 'Demo/fake_ue.json': json.dumps(opts).encode('utf-8'),
                'Demo/Config/DefaultEngine.ini': self.engine_ini.encode('utf-8')}

    def starts(self) -> list:
        """The command line of every start so far."""
        return [json.loads(line) for line in self.started.read_text(encoding='utf-8').splitlines()] \
            if self.started.exists() else []


class NoEngineHarness(ProjectHarness):

    def make_engine(self, root) -> Path:
        self.started = Path(root).parent / 'starts.txt'
        write(Path(root) / 'Engine', ENGINE_FILES)
        return Path(root) / 'no-editor'

    def make_profile(self) -> None:
        """Only a start needs one."""

    def reserve_deps(self):
        deps = super().reserve_deps()
        deps.resolve = local_resolver(self.share)  # the share is a folder of this computer on every system
        return deps

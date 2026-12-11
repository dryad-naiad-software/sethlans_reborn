# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The glue tests' ``unreal`` stub holds only names on the verified list (UP-PL-2)."""
import types

from tests.unit.unreal_plugin import _glue_stub
from tools.ue_api import extract_names, names_file

DATA = names_file.load(extract_names.DATA_FILE)


def test_the_stub_exposes_only_listed_names():
    """UP-PL-2: module names, ``X.y`` statics and the fake classes' methods are on ``ue_api_names.json``."""
    module = _glue_stub.make_unreal(_glue_stub.State())
    top = {name for name in dir(module) if not name.startswith("_")}
    static = {f"{name}.{attr}" for name in top if isinstance(getattr(module, name), types.SimpleNamespace)
              for attr in vars(getattr(module, name))}
    members = {name for cls in (_glue_stub.Named, _glue_stub.Soft, _glue_stub.Graph, _glue_stub.Job, _glue_stub.Queue,
                                _glue_stub.QueueSubsystem) for name, value in vars(cls).items()
               if callable(value) and not name.startswith("_")}
    for category, found in (("unreal", top - {"state"}), ("static", static), ("members", members)):
        assert found <= names_file.names(DATA, category), found - names_file.names(DATA, category)

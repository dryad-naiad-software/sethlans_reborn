# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A made-up POSIX computer for the Linux rules (#749): files, owners, groups and mounts, on any system."""
import io
import stat
from types import SimpleNamespace

WORKER, STRANGER, ROOT = 1000, 1001, 0
ENGINE = '/opt/UE_5.8'
BUILD_VERSION = ('{"MajorVersion": 5, "MinorVersion": 8, "PatchVersion": 4, "Changelist": 58902052, '
                 '"BranchName": "++UE5+Release-5.8"}')
PROGRAMS = ('UnrealEditor-Cmd', 'ShaderCompileWorker', 'zenserver')


def mount_line(ident, parent, point, fs_type, source='/dev/sda1'):
    return f'{ident} {parent} 8:{ident} / {point} rw,relatime shared:{ident} - {fs_type} {source} rw\n'


ROOT_DISK = mount_line(22, 1, '/', 'ext4')


class FakeFacts:
    """Stands in for ``posix_facts.PosixFacts``. ``touched`` lists every path that was really looked at."""

    def __init__(self, uid=WORKER, mounts=ROOT_DISK):
        self.uid, self.mounts, self.touched = uid, mounts, []
        self.nodes, self.links, self.texts = {}, {}, {}
        self.capabilities, self.access_lists, self.not_runnable = set(), set(), set()
        self.members = {WORKER: {WORKER}}  # the worker's own group, with nobody else in it
        self.made, self.listed = [], []
        self.folder('/')

    def _node(self, path, kind, mode, uid, gid):
        self.nodes[path] = SimpleNamespace(st_mode=kind | mode, st_uid=uid, st_gid=gid)

    def folder(self, path, mode=0o755, uid=ROOT, gid=ROOT):
        """Make or change a folder; missing folders above it belong to root."""
        parent = path.rpartition('/')[0]
        if parent and parent not in self.nodes:
            self.folder(parent)
        self._node(path, stat.S_IFDIR, mode, uid, gid)

    def file(self, path, text='', mode=0o755, uid=ROOT, gid=ROOT):
        if path.rpartition('/')[0] not in self.nodes:
            self.folder(path.rpartition('/')[0])
        self._node(path, stat.S_IFREG, mode, uid, gid)
        self.texts[path] = text

    def link(self, path, target, uid=ROOT):
        self._node(path, stat.S_IFLNK, 0o777, uid, uid)
        self.links[path] = target

    # -- what the worker asks --
    def euid(self):
        return self.uid

    def lstat(self, path):
        self.touched.append(path)
        if path not in self.nodes:
            raise FileNotFoundError(path)
        return self.nodes[path]

    def readlink(self, path):
        return self.links[path]

    def may_execute(self, path):
        return path not in self.not_runnable

    def has_capability(self, path):
        return path in self.capabilities

    def has_access_list(self, path):
        return path in self.access_lists

    def names(self, folder, most):
        self.listed.append(folder)
        return [path.rpartition('/')[2] for path in self.nodes if path.rpartition('/')[0] == folder][:most]

    def primary_group(self, uid):
        return uid

    def group_members(self, gid):
        return frozenset(self.members.get(gid, ()))

    def mountinfo(self):
        return self.mounts

    def mkdir(self, path, mode):
        self.made.append((path, mode))
        self.folder(path, mode, uid=self.uid, gid=self.uid)

    def open(self, path, **_kwargs):
        return io.StringIO(self.texts['/' + '/'.join(p for p in str(path).replace('\\', '/').split('/') if p)])


def engine_computer(root=ENGINE, **kwargs):
    """A computer with a good engine in ``root``."""
    facts = FakeFacts(**kwargs)
    facts.file(f'{root}/Engine/Build/Build.version', BUILD_VERSION, mode=0o644)
    for name in PROGRAMS:
        facts.file(f'{root}/Engine/Binaries/Linux/{name}')
    return facts

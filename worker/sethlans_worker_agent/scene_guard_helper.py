# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Blender-side source of the scene guard (UR-SC-4); see ``scene_guard_script`` for what it does.

``GUARD_HELPER`` is pasted into the settings script and into the script that
registers the ``load_post`` handler. It runs inside Blender, so it uses
nothing but ``os``, ``sys``, ``warnings``, ``bpy`` and the path rule of
``shared.scene_path_rules`` (pasted first, ``sg_lexical_parts``).
``scene_guard_stamps.STAMPS_SOURCE`` (``_sg_stamps_off``) is pasted in too.
"""
from sethlans_worker_agent import scene_guard_stamps
from shared import scene_path_rules

_HELPER_BODY = r"""
import os
import sys
import warnings

_SG_PATHS = ('FILE_PATH', 'DIR_PATH')
_SG_SKIP_COLLECTIONS = frozenset(('screens', 'window_managers', 'workspaces', 'brushes', 'palettes',
                                  'paint_curves', 'all_ids'))
_SG_SKIP_TYPES = frozenset(('ImagePackedFile', 'LibraryWeakReference', 'BlendImportContextLibrary',
                            'Depsgraph', 'DepsgraphObjectInstance', 'DepsgraphUpdate'))
_SG_SKIP_PROPS = frozenset((('RenderSettings', 'filepath'),))
_SG_FILE_OUTPUT = 'CompositorNodeOutputFile'
_SG_FIX = (" Set it to a path relative to the scene, starting with //, inside the scene's folder,"
           " or pack the file into the .blend.")


def _sg_types():
    found = {}
    for name in dir(bpy.types):
        try:
            rna = getattr(bpy.types, name).bl_rna
        except (AttributeError, TypeError, RuntimeError):
            continue
        found[rna.identifier] = rna
    return found


def _sg_relevant(types):
    # The identifiers of the types that hold a path property or can reach one.
    reach, parent = {}, {}
    relevant = set()
    for name, rna in types.items():
        reach[name] = set()
        for prop in rna.properties:
            if prop.type == 'STRING' and prop.subtype in _SG_PATHS + ('FILE_NAME',):
                relevant.add(name)
            elif prop.type in ('POINTER', 'COLLECTION') and prop.fixed_type is not None:
                reach[name].add(prop.fixed_type.identifier)
        if rna.base is not None:
            parent[name] = rna.base.identifier
    changed = True
    while changed:
        changed = False
        for name in types:
            if name not in relevant and any(target in relevant for target in reach[name]):
                relevant.add(name)
                changed = True
            above = parent.get(name)
            if name in relevant and above is not None and above not in relevant:
                relevant.add(above)  # a pointer typed by the base type may hold this one
                changed = True
    return frozenset(types), frozenset(relevant)


def _sg_fold(path):
    return os.path.normcase(os.path.abspath(path)).replace('\\', '/').rstrip('/')


def _sg_fail(where, value, reason):
    raise RuntimeError("Scene check failed: %s %s: %s.%s" % (where, ascii(value), reason, _SG_FIX))


def _sg_resolve(text, base):
    # The parts of a path below the root. The text is judged first; only a path that looks inside
    # reaches realpath, which catches a link out. ValueError says why a path is refused.
    parts = sg_lexical_parts(text, base)
    real = os.path.normcase(os.path.realpath(os.path.join(_SG_ROOT_RAW, *parts)))
    try:
        inside = os.path.commonpath((_SG_ROOT_REAL, real)) == _SG_ROOT_REAL
    except ValueError:
        inside = False
    if not inside:
        raise ValueError("it leads out of the scene's folder through a link")
    return parts


def _sg_base(library):
    # The folder (parts below the root) of the file a linked ID's relative paths are read against.
    if library is None:
        return _SG_MAIN_BASE
    key = library.as_pointer()
    if key not in _SG_LIBS:
        try:
            _SG_LIBS[key] = _sg_resolve(library.filepath, _SG_MAIN_BASE)[:-1]
        except ValueError as exc:
            _sg_fail("Library %s filepath" % ascii(library.name), library.filepath, str(exc))
    return _SG_LIBS[key]


def _sg_name_ok(value):
    # A name below a folder: not absolute, no drive, no ``..`` part.
    parts = value.replace('\\', '/').split('/')
    return not (value.startswith(('/', '\\')) or ':' in value or '..' in parts)


def _sg_check_text(value, subtype, where, base):
    if not value:
        return
    if subtype == 'FILE_NAME':
        if not _sg_name_ok(value):
            _sg_fail(where, value, "it is not a plain file name")
        return
    try:
        _sg_resolve(value, base)
    except ValueError as exc:
        _sg_fail(where, value, str(exc))


def _sg_file_output(node, where):
    # Redirect a File Output node into the job's folder (4.x ``base_path``, 5.x ``directory``).
    folder = _SG_OUT.replace('\\', '/').rstrip('/') + '/file_output/'
    if hasattr(node, 'base_path'):
        node.base_path = folder
    elif hasattr(node, 'directory'):
        node.directory = folder
    else:
        raise RuntimeError("Scene check failed: %s has no output folder this check knows." % where)
    texts = [('file_name', getattr(node, 'file_name', None))]
    for name, attr in (('file_slots', 'path'), ('file_output_items', 'name')):  # layer_slots are layer names
        for index, item in enumerate(getattr(node, name, ())):
            texts.append(('%s[%d].%s' % (name, index, attr), getattr(item, attr, None)))
    for label, value in texts:
        if isinstance(value, str) and not _sg_name_ok(value):
            _sg_fail('%s %s' % (where, label), value, "it is not a plain file name")


def _sg_import_node(node, where):
    for socket in node.inputs:
        if socket.is_linked and socket.type == 'STRING':
            raise RuntimeError("Scene check failed: %s input %s is linked; an Import node must hold a plain "
                               "path in the node itself." % (where, ascii(socket.name)))


def _sg_packed(struct):
    if getattr(struct, 'packed_file', None) is not None:
        return True
    files = getattr(struct, 'packed_files', None)
    return files is not None and len(files) > 0


def _sg_read(struct, name):
    try:
        return getattr(struct, name)
    except (AttributeError, TypeError, RuntimeError):
        return None


def _sg_item_name(item, index):
    name = getattr(item, 'name', None)
    return ascii(name) if isinstance(name, str) and name else str(index)


def _sg_walk(struct, where, base, seen, top=False):
    if struct is None:
        return
    rna = struct.bl_rna
    name = rna.identifier
    if not top and isinstance(struct, bpy.types.ID) and not struct.is_embedded_data:
        return  # a link to another ID: that ID is walked on its own
    key = (struct.as_pointer(), name)
    if key in seen or name in _SG_SKIP_TYPES or (name in _SG_KNOWN and name not in _SG_RELEVANT):
        return
    seen.add(key)
    if name == _SG_FILE_OUTPUT:
        return _sg_file_output(struct, where)
    if name.startswith('GeometryNodeImport'):
        _sg_import_node(struct, where)
    packed = _sg_packed(struct)
    for prop in rna.properties:
        if prop.identifier != 'rna_type':
            _sg_property(struct, name, prop, where, base, seen, packed)


def _sg_property(struct, type_name, prop, where, base, seen, packed):
    pid = prop.identifier
    if prop.type == 'STRING':
        if prop.subtype in _SG_PATHS + ('FILE_NAME',) and not packed and (type_name, pid) not in _SG_SKIP_PROPS:
            value = getattr(struct, pid)  # a path property that cannot be read fails the job
            if not (type_name == 'VectorFont' and value == '<builtin>'):
                _sg_check_text(value, prop.subtype, '%s %s' % (where, pid), base)
        return
    if prop.type not in ('POINTER', 'COLLECTION') or prop.fixed_type is None:
        return
    target = prop.fixed_type.identifier
    if target in _SG_KNOWN and target not in _SG_RELEVANT:
        return
    value = _sg_read(struct, pid)
    if value is None:
        return
    if prop.type == 'POINTER':
        _sg_walk(value, '%s %s' % (where, pid), base, seen)
        return
    for index, item in enumerate(value):
        _sg_walk(item, '%s %s[%s]' % (where, pid, _sg_item_name(item, index)), base, seen)


def _sethlans_scene_guard(work_root, output_dir):
    global _SG_ROOT_RAW, _SG_ROOT_REAL, _SG_OUT, _SG_MAIN_BASE, _SG_LIBS, _SG_KNOWN, _SG_RELEVANT
    _SG_ROOT_RAW = os.path.abspath(work_root)
    _SG_ROOT_REAL = os.path.normcase(os.path.realpath(_SG_ROOT_RAW))
    _SG_OUT, _SG_LIBS = output_dir, {}
    root, main = _sg_fold(work_root), _sg_fold(os.path.dirname(bpy.data.filepath))
    if main != root and not main.startswith(root + '/'):
        raise RuntimeError("Scene check failed: the scene file is not in the job's work copy.")
    _SG_MAIN_BASE = tuple(part for part in main[len(root):].split('/') if part)
    _SG_KNOWN, _SG_RELEVANT = _sg_relevant(_sg_types())
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')  # reading every property touches the deprecated ones
        for scene in bpy.data.scenes:
            scene.cycles.shading_system = False  # Open Shading Language off
        _sg_stamps_off()  # no machine name or path in the image metadata, the whole file at once (UR-OW-7)
        seen = set()
        for prop in bpy.data.bl_rna.properties:
            if prop.type != 'COLLECTION' or prop.identifier in _SG_SKIP_COLLECTIONS:
                continue
            for block in getattr(bpy.data, prop.identifier):
                if not isinstance(block, bpy.types.ID):
                    continue
                base = _SG_MAIN_BASE if isinstance(block, bpy.types.Library) else _sg_base(block.library)
                _sg_walk(block, '%s %s' % (type(block).__name__, ascii(block.name)), base, seen, top=True)


def _sethlans_register_scene_guard(work_root, output_dir, marker, exit_code):
    @bpy.app.handlers.persistent
    def _sethlans_guard_handler(*_args):
        try:
            _sethlans_scene_guard(work_root, output_dir)
        except BaseException as exc:  # fail closed: any error refuses the scene
            sys.stderr.write("\n%s%s\n" % (marker, ' '.join(str(exc).split()) or type(exc).__name__))
            sys.stderr.flush()
            sys.stdout.flush()
            os._exit(exit_code)
    bpy.app.handlers.load_post.append(_sethlans_guard_handler)
"""


GUARD_HELPER = scene_path_rules.SOURCE + scene_guard_stamps.STAMPS_SOURCE + _HELPER_BODY

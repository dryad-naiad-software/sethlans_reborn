# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene's own settings (Blender scenes SC-RD-6).

"The scene" is ``FileGlobal.curscene``; with no ``GLOB``, or a pointer
that does not resolve to a kept ``SC`` block, the first ``SC`` block. Each
value is read by DNA name from the kept prefixes and is ``None`` when it is
missing, unreadable or outside its range. Cycles' samples and feature set
come from the ``cycles`` ID-property group (``samples``; square samples in
old files, D7). The 2.7x engines ``BLENDER_RENDER`` and ``BLENDER_GAME``
map to Eevee, as Blender 2.80+ switches them on load (D10).

``no_camera`` follows Blender's render check (SC-RD-8): with no
``Scene.camera``, Blender takes a camera object from the view layer
(``check_valid_camera``), and a scene whose sequencer has strips
(``R_DOSEQ`` and ``Editing.seqbase.first``, ``RE_seq_render_active``)
needs none. It is ``True`` only when all three are known to be absent.
``partial`` and ``dropped_files`` report what the kept budget dropped.
"""
from typing import Optional

from shared.blend_reader.blocks import EDITING, EXTERNAL_CODES, GLOB, OBJECT, SCENE, Block, Pass
from shared.blend_reader.idprops import IdProps
from shared.blend_reader.samples import CyclesGroup
from shared.blend_reader.sdna import Accessor
from shared.blend_reader.text import ENGINE_CHARS, NAME_CHARS, text_from_bytes
from shared.blend_reader.versions import version_text

MAXFRAME = 1_048_574
MAX_SCENE_NAMES = 50
R_DOCOMP = 1 << 6
R_DOSEQ = 1 << 0
OB_CAMERA = 11
ENGINE_CHOICES = {
    'CYCLES': 'CYCLES',
    'BLENDER_EEVEE': 'BLENDER_EEVEE_NEXT',
    'BLENDER_EEVEE_NEXT': 'BLENDER_EEVEE_NEXT',
    'BLENDER_WORKBENCH': 'WORKBENCH',
    'BLENDER_RENDER': 'BLENDER_EEVEE_NEXT',  # 2.7x; versioning_280.cc switches it to Eevee (D10)
    'BLENDER_GAME': 'BLENDER_EEVEE_NEXT',
}

SCENE_KEYS = (
    'scene_name', 'engine', 'engine_choice', 'frame_start', 'frame_end', 'frame_current', 'frame_step',
    'resolution_x', 'resolution_y', 'resolution_percentage', 'fps', 'fps_base', 'eevee_samples',
    'cycles_samples', 'cycles_feature_set', 'camera_name', 'uses_compositor', 'saved_with', 'min_blender',
    'scene_count', 'scene_names',
)


def ranged(value, low, high):
    """``value`` when it is a number within ``[low, high]``, else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if low <= value <= high else None


def id_name(acc: Accessor, block: Optional[Block]) -> Optional[str]:
    """``id.name`` of an ID block without its two-letter code (text rule)."""
    if block is None:
        return None
    raw = acc.value(block.data, acc.dna.struct_name(block.sdna), 'id.name')
    return None if raw is None else text_from_bytes(raw[2:], NAME_CHARS)


class SceneReader:
    """Reads the SC-RD-6 values from one block pass."""

    def __init__(self, result: Pass, acc: Accessor, list_steps: int):
        self.result = result
        self.acc = acc
        self.props = IdProps(acc, result.by_old, list_steps)
        self.scene = self._current_scene()
        self.struct = acc.dna.struct_name(self.scene.sdna) if self.scene else None

    def _current_scene(self) -> Optional[Block]:
        glob = self.result.glob
        if glob is not None:
            pointer = self.acc.value(glob.data, self.acc.dna.struct_name(glob.sdna), 'curscene')
            block = self.result.by_old.get(pointer) if pointer else None
            if block is not None and block.code == b'SC\0\0':
                return block
        return self.result.scenes[0] if self.result.scenes else None

    def get(self, path: str):
        return None if self.scene is None else self.acc.value(self.scene.data, self.struct, path)

    def _engine(self) -> Optional[str]:
        raw = self.get('r.engine')
        return None if raw is None else text_from_bytes(raw, ENGINE_CHARS)

    def _has_field(self, path: str) -> bool:
        return self.struct is not None and self.acc.dna.field(self.struct, path) is not None

    def _glob(self, path: str):
        glob = self.result.glob
        return None if glob is None else self.acc.value(glob.data, self.acc.dna.struct_name(glob.sdna), path)

    def _cycles(self):
        if self.scene is None:
            return None, None
        version = self.result.header.version
        cycles = CyclesGroup(self.props, self.get, self._has_field, version)
        subversion = self._glob('subversion')
        samples = cycles.samples(version, subversion if isinstance(subversion, int) else None)
        return samples, cycles.feature_set()

    def _camera(self) -> Optional[str]:
        pointer = self.get('camera')
        block = self.result.by_old.get(pointer) if pointer else None
        return id_name(self.acc, block) if block is not None and block.code == b'OB\0\0' else None

    def _compositor(self) -> Optional[bool]:
        scemode = self.get('r.scemode')
        if scemode is None:
            return None
        if self.struct and self.acc.dna.field(self.struct, 'compositing_node_group') is not None:
            tree = self.get('compositing_node_group')
            has_tree = None if tree is None else tree != 0
        else:
            use_nodes, nodetree = self.get('use_nodes'), self.get('nodetree')
            has_tree = None if use_nodes is None or nodetree is None else (use_nodes != 0 and nodetree != 0)
        return None if has_tree is None else bool(scemode & R_DOCOMP) and has_tree

    def _camera_object(self) -> Optional[bool]:
        """A kept ``OB`` block is a camera; ``None`` when objects were dropped."""
        for block in self.result.objects:
            if self.acc.value(block.data, self.acc.dna.struct_name(block.sdna), 'type') == OB_CAMERA:
                return True
        return None if self.result.dropped[OBJECT] else False

    def _sequencer_strips(self) -> Optional[bool]:
        """The sequencer is on and has strips; ``None`` when unknown."""
        scemode, editing = self.get('r.scemode'), self.get('ed')
        if scemode is None or editing is None:
            return None
        if not scemode & R_DOSEQ or editing == 0:
            return False
        block = self.result.by_old.get(editing)
        if block is None or self.acc.dna.struct_name(block.sdna) != EDITING:
            return None
        first = self.acc.value(block.data, EDITING, 'seqbase.first')
        return None if first is None else first != 0

    def no_camera(self) -> bool:
        """Blender would find no camera and render no sequencer strips (SC-RD-8)."""
        if self.get('camera') != 0:
            return False
        return self._camera_object() is False and self._sequencer_strips() is False

    def partial(self) -> bool:
        """Scene settings may be missing because the kept budget dropped a prefix (SC-RD-5)."""
        dropped = self.result.dropped
        run_cut = self.scene is not None and self.result.run_incomplete(self.scene)
        return bool(dropped[SCENE] or dropped[GLOB] or dropped[OBJECT] or run_cut)

    def dropped_files(self) -> int:
        """External-file blocks the kept budget dropped, so never checked (SC-RD-7)."""
        return sum(self.result.dropped[code] for code in EXTERNAL_CODES)

    def values(self) -> dict:
        """The SC-RD-6 ``scene_info`` values, in ``SCENE_KEYS`` order."""
        engine = self._engine()
        samples, feature_set = self._cycles()
        names = [id_name(self.acc, block) for block in self.result.scenes[:MAX_SCENE_NAMES]]
        return {
            'scene_name': id_name(self.acc, self.scene),
            'engine': engine,
            'engine_choice': ENGINE_CHOICES.get(engine),
            'frame_start': ranged(self.get('r.sfra'), 0, MAXFRAME),
            'frame_end': ranged(self.get('r.efra'), 0, MAXFRAME),
            'frame_current': ranged(self.get('r.cfra'), -MAXFRAME, MAXFRAME),
            'frame_step': ranged(self.get('r.frame_step'), 1, MAXFRAME),
            'resolution_x': ranged(self.get('r.xsch'), 4, 65_536),
            'resolution_y': ranged(self.get('r.ysch'), 4, 65_536),
            'resolution_percentage': ranged(self.get('r.size'), 1, 32_767),
            'fps': ranged(self.get('r.frs_sec'), 1, 1_000),
            'fps_base': _fps_base(self.get('r.frs_sec_base')),
            'eevee_samples': ranged(self.get('eevee.taa_render_samples'), 1, 2_147_483_647),
            'cycles_samples': samples,
            'cycles_feature_set': feature_set,
            'camera_name': self._camera(),
            'uses_compositor': self._compositor(),
            'saved_with': version_text(self.result.header.version),
            'min_blender': version_text(self._glob('minversion')),
            'scene_count': self.result.scene_count,
            'scene_names': [name for name in names if name is not None],
        }


def _fps_base(value) -> Optional[float]:
    if not isinstance(value, float) or not 0 < value <= 100:
        return None
    return value

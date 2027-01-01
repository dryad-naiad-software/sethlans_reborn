# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The render pass nodes of the stub ``unreal`` module (``_ue_stub``, which re-exports all of this)."""
from tests.unit.worker.unreal._ue_stub_mrq import MovieGraphNode, _Strict


class MovieGraphRenderPassNode(MovieGraphNode):
    pass


class MovieGraphImagePassBaseNode(_Strict, MovieGraphRenderPassNode):
    """UE 5.8.4: every image pass node (deferred, path tracer, panoramic, object ID) has the spatial samples."""
    DEFAULTS = {'override_spatial_sample_count': False, 'spatial_sample_count': 1}


class MovieGraphDeferredRenderPassNode(MovieGraphImagePassBaseNode):
    pass


class MovieGraphPathTracerRenderPassNode(MovieGraphImagePassBaseNode):
    """``MovieGraphPathTracerPassNode.cpp``: the class default is 2 frames, used when no node overrides it."""
    DEFAULTS = {**MovieGraphImagePassBaseNode.DEFAULTS, 'override_frame_count': False, 'frame_count': 2}


class MovieGraphWidgetRendererBaseNode(_Strict, MovieGraphRenderPassNode):
    """``MovieGraphWidgetRendererBaseNode.h:28-33``: what it draws goes into the other renderers' pictures by default."""
    DEFAULTS = {'override_b_composite_onto_final_image': False, 'composite_onto_final_image': True}


class MovieGraphUIRendererNode(MovieGraphWidgetRendererBaseNode):
    pass


class MovieGraphBurnInNode(MovieGraphWidgetRendererBaseNode):
    """The old Burn In node (``MovieGraphBurnInNode.h:22``)."""


PASS_CLASSES = (MovieGraphRenderPassNode, MovieGraphImagePassBaseNode, MovieGraphDeferredRenderPassNode,
                MovieGraphPathTracerRenderPassNode, MovieGraphWidgetRendererBaseNode, MovieGraphUIRendererNode,
                MovieGraphBurnInNode)

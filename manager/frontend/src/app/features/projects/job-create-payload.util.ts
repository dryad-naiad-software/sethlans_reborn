// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { generateOutputFilePattern, buildOutputSettings, parseTilingConfig } from './render-payload.util';
import { featureSetToSend, sceneRenderSettings, ResolutionMode } from './scene-prefill.util';
import { CreateJobRequest } from '../../core/services/job.service';
import { CreateTiledJobRequest } from '../../core/services/tiled-job.service';
import { CreateAnimationRequest, VideoFramerate } from '../../core/services/animation.service';
import { JobPriority, priorityField } from '../../core/services/priority.util';
import { CyclesFeatureSet, SceneInfo } from '../../core/services/scene-info.types';

interface FormValues {
  name: string | null;
  priority?: JobPriority | null;
  renderEngine: string | null;
  renderDevice: string | null;
  samples: number | null;
  featureSet: CyclesFeatureSet | null;
  resolutionX: number | null;
  resolutionY: number | null;
  resolutionPercentage: number | null;
  outputFormat: string | null;
  jpegQuality: number | null;
  colorDepth: string | null;
  frame: number | null;
  tilingConfig: string | null;
  startFrame: number | null;
  endFrame: number | null;
  frameStep: number | null;
  animTilingConfig: string | null;
  generateVideo: boolean | null;
  videoPreset: string | null;
  videoFramerate: VideoFramerate | null;
  videoContainer: string | null;
  videoCodec: string | null;
  videoCrf: number | null;
}

/**
 * What the payload is diffed against (Blender scenes SC-FM-3): the scene's
 * values (`null`: none, so every value is sent) and whether the Cycles
 * feature set field is shown.
 */
export interface SceneContext {
  info: SceneInfo | null;
  featureSetShown: boolean;
}

const NO_SCENE: SceneContext = { info: null, featureSetShown: false };

/** The scene-diffed keys plus the output-format keys, which are always sent. */
function renderSettings(v: FormValues, scene: SceneContext, mode: ResolutionMode): Record<string, unknown> {
  return {
    ...sceneRenderSettings(v, scene.info, mode),
    ...buildOutputSettings(v.outputFormat!, v.jpegQuality!, v.colorDepth!),
  };
}

/** The job fields every payload sends. */
function engineFields(v: FormValues, scene: SceneContext) {
  return {
    render_engine: v.renderEngine!, render_device: v.renderDevice!,
    cycles_feature_set: featureSetToSend(v.featureSet, scene.info, scene.featureSetShown),
    ...priorityField(v.priority),
  };
}

/** Build the API payload for a single render job. */
export function buildSingleJobPayload(
  v: FormValues, assetId: number, scene: SceneContext = NO_SCENE,
): CreateJobRequest {
  return {
    name: v.name!, asset_id: assetId,
    output_file_pattern: generateOutputFilePattern(v.name!, v.outputFormat!),
    start_frame: v.frame!, end_frame: v.frame!,
    ...engineFields(v, scene),
    render_settings: renderSettings(v, scene, 'plain'),
  };
}

/** Build the API payload for a tiled render job; the 100 % resolution is the final size fields. */
export function buildTiledJobPayload(
  v: FormValues, projectId: string, assetId: number, scene: SceneContext = NO_SCENE,
): CreateTiledJobRequest {
  const t = parseTilingConfig(v.tilingConfig!);
  return {
    name: v.name!, project: projectId, asset_id: assetId,
    final_resolution_x: v.resolutionX!, final_resolution_y: v.resolutionY!,
    tile_count_x: t.tile_count_x, tile_count_y: t.tile_count_y,
    ...engineFields(v, scene),
    render_settings: renderSettings(v, scene, 'tiled-job'),
  };
}

/** Build the API payload for an animation job. */
export function buildAnimationPayload(
  v: FormValues, projectId: string, assetId: number, scene: SceneContext = NO_SCENE,
): CreateAnimationRequest {
  const mode: ResolutionMode = v.animTilingConfig && v.animTilingConfig !== 'NONE' ? 'tiled-animation' : 'plain';
  const payload: CreateAnimationRequest = {
    name: v.name!, project: projectId, asset_id: assetId,
    output_file_pattern: generateOutputFilePattern(v.name!, v.outputFormat!),
    start_frame: v.startFrame!, end_frame: v.endFrame!, frame_step: v.frameStep!,
    tiling_config: v.animTilingConfig!,
    ...engineFields(v, scene),
    render_settings: renderSettings(v, scene, mode),
  };
  if (v.generateVideo) {
    payload.video_settings = {
      preset: v.videoPreset!, container: v.videoContainer!,
      codec: v.videoCodec!, framerate: v.videoFramerate!, crf: v.videoCrf!,
    };
  }
  return payload;
}

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { CyclesFeatureSet } from '../../core/services/scene-info.types';
import { JobPrefillData } from '../projects/job-create-form.types';
import { parseRenderSettings } from '../projects/render-payload.util';
import { BlenderRecord } from './top-render.data';

/** The settings of a render, to fill the form for a new one. */
export function prefillOf(record: BlenderRecord): JobPrefillData {
  const common = {
    renderEngine: record.render_engine, renderDevice: record.render_device,
    featureSet: record.cycles_feature_set as CyclesFeatureSet, ...parseRenderSettings(record.render_settings),
  };
  if ('tile_count_x' in record) {
    return {
      ...common, renderType: 'tiled', resolutionX: record.final_resolution_x, resolutionY: record.final_resolution_y,
      tilingConfig: `${record.tile_count_x}x${record.tile_count_y}`,
    };
  }
  if ('frame_step' in record) {
    return {
      ...common, renderType: 'animation', startFrame: record.start_frame, endFrame: record.end_frame,
      frameStep: record.frame_step, animTilingConfig: record.tiling_config,
    };
  }
  return { ...common, renderType: 'single', frame: record.start_frame };
}

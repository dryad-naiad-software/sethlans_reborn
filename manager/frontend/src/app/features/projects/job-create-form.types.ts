// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import type { CyclesFeatureSet, SceneInfo } from '../../core/services/scene-info.types';

export type RenderType = 'single' | 'tiled' | 'animation';

/** Values of an earlier job ("re-render"); each one given wins over the scene's. */
export interface JobPrefillData {
  renderType: RenderType;
  renderEngine?: string;
  renderDevice?: string;
  samples?: number;
  /** The job's `cycles_feature_set`; `SCENE` (or absent) starts from the scene's own. */
  featureSet?: CyclesFeatureSet;
  resolutionX?: number;
  resolutionY?: number;
  resolutionPercentage?: number;
  frame?: number;
  tilingConfig?: string;
  startFrame?: number;
  endFrame?: number;
  frameStep?: number;
  animTilingConfig?: string;
}

export interface JobCreateDialogData {
  projectId: string;
  assetId: number;
  /**
   * The asset's scene settings when its read is `ready` (Blender scenes
   * SC-FM-2); `null` or absent means no scene values (SC-FM-4).
   */
  sceneInfo?: SceneInfo | null;
  /** The project's Blender series (e.g. `4.5`): the feature set shows only below 5.0. */
  blenderSeries?: string | null;
  prefill?: JobPrefillData;
}

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** Test fixtures: `Asset` rows as `/api/assets/` returns them. */
import { Asset } from './asset.service';
import { Project } from './project.service';

/** A `.blend` scene asset; its read did not run (`scene_status` blank) unless overridden. */
export function blenderAssetFixture(project: Project, overrides: Partial<Asset> = {}): Asset {
  return {
    id: 1, name: 'scene.blend', source_type: 'blend_file', blend_path: '', file_name: 'scene.blend',
    scene_kind: 'blend', scene_sha256: 'a'.repeat(64), scene_size: 1024, blend_candidates: [],
    scene_status: '', scene_info: null, scene_error: '',
    archive_path: '', uproject_path: '', archive_sha256: '', overlay_path: '', overlay_sha256: '',
    created_at: '2025-06-01T00:00:00Z', project: project.id, project_details: project,
    ...overrides,
  };
}

/** A shared-project (Unreal) asset: no scene file, so every scene field is blank. */
export function unrealAssetFixture(project: Project, overrides: Partial<Asset> = {}): Asset {
  return blenderAssetFixture(project, {
    name: 'snapshot', source_type: 'shared_project', file_name: '', scene_kind: '',
    scene_sha256: '', scene_size: null, archive_path: 'incoming/scene.zip',
    uproject_path: 'Scene/Scene.uproject', archive_sha256: 'c'.repeat(64),
    ...overrides,
  });
}

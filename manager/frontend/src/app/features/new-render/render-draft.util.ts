// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/**
 * What was entered for a render that has not been started, kept for this tab
 * so a reload loses nothing. It goes when the render starts.
 */
import { JobCreateDialogData, RenderType } from '../projects/job-create-form.types';
import { RenderForm } from './render-form';

export type NewProjectMode = 'guided' | 'advanced';

export interface RenderDraft {
  mode?: NewProjectMode;
  assetId?: number;
  /** The earlier render the form started from, '' for none. */
  from?: string;
  renderType?: RenderType;
  values?: Record<string, unknown>;
  sizeOther?: boolean;
  samplesOther?: boolean;
}

export type DraftProject = JobCreateDialogData['projectId'];

const key = (projectId: DraftProject) => `sethlans.new-render.${projectId}`;

export function readDraft(projectId: DraftProject): RenderDraft {
  try {
    return JSON.parse(sessionStorage.getItem(key(projectId)) ?? '{}') as RenderDraft;
  } catch {
    return {};
  }
}

export function writeDraft(projectId: DraftProject, draft: RenderDraft): void {
  try {
    sessionStorage.setItem(key(projectId), JSON.stringify(draft));
  } catch { /* no storage: a reload starts from the scene's values again */ }
}

export function dropDraft(projectId: DraftProject): void {
  try {
    sessionStorage.removeItem(key(projectId));
  } catch { /* nothing was kept */ }
}

/** Puts the kept values back, when they belong to this scene and the same start. */
export function applyDraft(model: RenderForm, draft: RenderDraft, assetId: number, from: string): void {
  if (!draft.values || !draft.renderType || draft.assetId !== assetId || (draft.from ?? '') !== from) return;
  model.renderType = draft.renderType;
  model.form.patchValue(draft.values);
  model.sizeOther = draft.sizeOther === true;
  model.samplesOther = draft.samplesOther === true;
  model.syncSamples();
  model.syncFrames();
}

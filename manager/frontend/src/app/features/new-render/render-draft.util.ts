// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/**
 * What was entered for a render that has not been started, kept for this tab
 * so a reload loses nothing. It goes when the render starts.
 */
import { DRAFT_PREFIX } from '../../core/services/render-drafts.util';
import { JobCreateDialogData, RenderType } from '../projects/job-create-form.types';
import { keepEntered, markEntered } from './entered-values.util';
import { RenderForm } from './render-form';

export type NewProjectMode = 'guided' | 'advanced';

export interface RenderDraft {
  /** Who entered it; another user does not get it. */
  user?: string;
  mode?: NewProjectMode;
  assetId?: number;
  /** The earlier render the form started from, '' for none. */
  from?: string;
  renderType?: RenderType;
  values?: Record<string, unknown>;
  /** Whether the form had the scene's values; without them only what was entered goes over those read since. */
  sceneRead?: boolean;
  /** The fields the person changed: they stay when the scene is read later. */
  entered?: string[];
  sizeOther?: boolean;
  samplesOther?: boolean;
}

export type DraftProject = JobCreateDialogData['projectId'];

const key = (projectId: DraftProject) => `${DRAFT_PREFIX}render.${projectId}`;

/** The kept draft of this user; one of another user is dropped. */
export function readDraft(projectId: DraftProject, user: string | undefined): RenderDraft {
  try {
    const draft = JSON.parse(sessionStorage.getItem(key(projectId)) ?? '{}') as RenderDraft;
    if (draft.values && draft.user !== user) {
      dropDraft(projectId);
      return {};
    }
    return draft;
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
  if (draft.sceneRead === false && model.scene) {
    const old = new RenderForm({ scene: null, blenderSeries: model.blenderSeries, renderType: draft.renderType });
    applyDraft(old, draft, assetId, from);
    keepEntered(model, old);
    return;
  }
  model.renderType = draft.renderType;
  model.form.patchValue(draft.values);
  markEntered(model, draft.entered ?? []);
  model.sizeOther = draft.sizeOther === true;
  model.samplesOther = draft.samplesOther === true;
  model.syncSamples();
  model.syncFrames();
}

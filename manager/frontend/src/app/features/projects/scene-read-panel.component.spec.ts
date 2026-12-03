// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { ADMIN_ONLY_NOTE, SceneReadPanelComponent, sceneCallErrorText } from './scene-read-panel.component';
import { Asset } from '../../core/services/asset.service';
import { Project } from '../../core/services/project.service';
import { blenderAssetFixture } from '../../core/services/asset.fixtures';

const PROJECT = { id: 'p', name: 'P' } as Project;

describe('sceneCallErrorText (SC-FM-1 refusals)', () => {
  const cases: [string, { error?: Record<string, unknown> } | null, string][] = [
    ['the first field error', { error: { blend_path: ['Not in the zip.'], detail: 'ignored' } }, 'Not in the zip.'],
    ['the detail when no field error', { error: { detail: 'Not allowed.' } }, 'Not allowed.'],
    ['the fallback with no body', null, 'Fallback'],
  ];
  for (const [label, err, expected] of cases) {
    it(`gives ${label}`, () => {
      expect(sceneCallErrorText(err, 'Fallback')).toBe(expected);
    });
  }
});

/** Owner decision 2026-12-03 (a): a non-admin sees a note instead of the buttons. */
describe('SceneReadPanelComponent for a non-admin', () => {
  const statuses: [string, Partial<Asset>, string][] = [
    ['choose', { scene_status: 'choose', blend_candidates: ['a.blend', 'b.blend'] }, 'Use this .blend'],
    ['failed', { scene_status: 'failed', scene_error: 'Timed out.' }, 'Read again'],
  ];
  for (const [status, overrides, label] of statuses) {
    it(`shows the ${status} state with the note and no "${label}" button`, async () => {
      await TestBed.configureTestingModule({ imports: [SceneReadPanelComponent, NoopAnimationsModule] }).compileComponents();
      const fixture = TestBed.createComponent(SceneReadPanelComponent);
      fixture.componentRef.setInput('asset', blenderAssetFixture(PROJECT, overrides));
      fixture.componentRef.setInput('canAct', false);
      fixture.detectChanges();
      const el: HTMLElement = fixture.nativeElement;
      expect(el.textContent).toContain(ADMIN_ONLY_NOTE);
      expect(el.querySelector('button')).toBeNull();
    });
  }
});

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Location } from '@angular/common';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { AuthService } from '../../core/services/auth.service';
import { PERSON_USER } from '../../core/services/auth.fixtures';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { refusal } from '../project-page/fake-api.fixtures';
import { NewRender, sceneAsset } from './new-render-page.harness.spec';
import { readDraft, writeDraft } from './render-draft.util';

const RENDERS = 'projects/p1/renders/';
const ONE_RENDER = { count: 1, results: [{ kind: 'animation', id: '1', name: 'Lighthouse' }] };
const RENDER = '/projects/p1/new-render';
const path = () => TestBed.inject(Location).path();

/** A new project whose scene is uploaded on this page. */
async function uploaded(savedWith = '4.5'): Promise<NewRender> {
  const page = new NewRender();
  page.api.answers['assets/'] = sceneAsset(s45SceneInfo({ saved_with: savedWith }));
  await page.open('/projects/new');
  await page.choose('lighthouse.blend');
  await page.click('.send-scene');
  return page;
}

describe('New project, coming back to it (#871)', () => {
  afterEach(() => sessionStorage.clear());

  for (const [what, renders] of [['has renders', ONE_RENDER], ['cannot say what it has', refusal(500, {})]] as const) {
    it(`a project that ${what} is not made any more: no change, no removal`, async () => {
      const page = new NewRender();
      page.api.answers[RENDERS] = renders;
      page.api.answers['assets/'] = [sceneAsset(s45SceneInfo({ saved_with: '4.2' }))];
      await page.open('/projects/new?project=p1&step=video');
      expect(path()).toBe('/projects/p1');
      expect(page.writes()).toEqual([]);
    });
  }

  it('"Remove project" looks for renders first and refuses when there are some', async () => {
    const page = await uploaded();
    page.api.answers[RENDERS] = ONE_RENDER;
    page.writes();
    page.find('.remove-project')!.focus();
    await page.click('.remove-project');
    expect(page.writes()).toEqual([]);
    expect(page.text('[role=alert]')).toBe('The project has renders by now, so it was not removed.');
    expect(page.find('.remove-project')).toBeNull();
    expect(document.activeElement).toBe(page.find('.scene-group'));
  });

  it('a reload keeps the Blender version that was chosen', async () => {
    const page = new NewRender();
    page.api.answers['assets/'] = [sceneAsset(s45SceneInfo({ saved_with: '4.2' }))];
    await page.open('/projects/new?project=p1');
    expect(page.writes()).toEqual([]);
  });

  it('the scene card holds the focus when "Upload scene" goes', async () => {
    const page = await uploaded();
    expect(document.activeElement).toBe(page.find('.scene-group'));
  });

  it('a refused render name can be corrected at the step it belongs to', async () => {
    const page = await uploaded();
    for (let i = 0; i < 4; i++) await page.click('.next-step');
    page.api.answers['animations/'] = refusal(400, { name: ['That name is taken.'] });
    await page.click('.start-render');
    expect(page.text('.step-heading')).toBe('What to render');
    expect(page.text('mat-error')).toBe('That name is taken.');
    await page.type('input[formControlName=name]', 'Anothe');
    expect(page.find('.refusal')).toBeNull();
    await page.type('input[formControlName=name]', 'Another');
    expect(page.find<HTMLInputElement>('input[formControlName=name]')!.value).toBe('Another');
  });
});

describe('New render, steps and drafts (#871)', () => {
  afterEach(() => sessionStorage.clear());

  it('asks for the engine step by step when the scene has one that cannot be rendered here', async () => {
    const page = new NewRender();
    page.api.answers['assets/'] = [sceneAsset(s45SceneInfo({ engine: 'LUXCORE', engine_choice: null }))];
    await page.open(`${RENDER}?step=what`);
    await page.click('.next-step');
    expect(page.find('mat-select[formControlName=renderEngine]')).not.toBeNull();
    await page.click('.next-step');
    expect(page.text('.needs')).toContain('the engine');
    expect(document.activeElement).toBe(page.find('mat-select[formControlName=renderEngine]'));
  });

  it('a refused "Next" puts the focus on the first wrong field', async () => {
    const page = await new NewRender().open(RENDER);
    await page.type('input[formControlName=endFrame]', '');
    page.find('.next-step')!.focus();
    await page.click('.next-step');
    expect(document.activeElement).toBe(page.find('input[formControlName=endFrame]'));
  });

  it('a video quality that is not sent does not hold "Next" once video is off', async () => {
    const page = await new NewRender().open(RENDER);
    await page.click('.next-step');
    await page.click('.next-step');
    await page.click('app-video-output-section mat-checkbox input');
    await page.click('app-video-output-section mat-select .mat-mdc-select-trigger');
    Array.from(document.querySelectorAll<HTMLElement>('mat-option')).find(o => o.textContent!.includes('Custom'))!.click();
    await page.settle();
    const crf = 'app-video-output-section input[type=number]';
    await page.type(crf, '99');
    await page.click('app-video-output-section mat-checkbox input');
    await page.click('.next-step');
    expect(page.text('.step-heading')).toBe('Check and start');
    expect(page.find<HTMLButtonElement>('.start-render')!.disabled).toBeFalse();
  });

  it('a wrong video quality does not stay once there is no animation', async () => {
    const page = await new NewRender().open(RENDER);
    await page.click('.next-step');
    await page.click('.next-step');
    await page.click('app-video-output-section mat-checkbox input');
    await page.click('app-video-output-section mat-select .mat-mdc-select-trigger');
    Array.from(document.querySelectorAll<HTMLElement>('mat-option')).find(o => o.textContent!.includes('Custom'))!.click();
    await page.settle();
    await page.type('app-video-output-section input[type=number]', '99');
    await TestBed.inject(Router).navigateByUrl(`${RENDER}?step=what`);
    await page.settle();
    await page.click('input[value=single]');
    await page.type('input[formControlName=frame]', '4');
    await page.click('.next-step');
    await page.click('.next-step');
    expect(page.text('.step-heading')).toBe('Check and start');
    expect(page.find<HTMLButtonElement>('.start-render')!.disabled).toBeFalse();
  });

  it('a draft goes to the user who entered it, and to nobody after sign-out', async () => {
    const draft = { values: { name: 'Mine' } };
    writeDraft('p1', { ...draft, user: PERSON_USER.username });
    expect(readDraft('p1', PERSON_USER.username).values).toEqual(draft.values);
    expect(readDraft('p1', 'somebody else')).toEqual({});
    expect(readDraft('p1', PERSON_USER.username)).toEqual({});

    writeDraft('p1', { ...draft, user: PERSON_USER.username });
    const page = new NewRender();
    page.api.answers['auth/logout/'] = {};
    TestBed.configureTestingModule({ providers: [page.api.provide()] });
    TestBed.inject(AuthService).logout().subscribe();
    expect(readDraft('p1', PERSON_USER.username)).toEqual({});
  });
});

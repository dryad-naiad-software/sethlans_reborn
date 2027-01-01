// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Location } from '@angular/common';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { refusal } from '../project-page/fake-api.fixtures';
import { NewRender, sceneAsset } from './new-render-page.harness.spec';

const path = () => TestBed.inject(Location).path();
const RENDER = '/projects/p1/new-render';

describe('New render, step by step (#871)', () => {
  afterEach(() => sessionStorage.clear());

  it('starts behind the scene it has, keeps the step in the address and goes back one step', async () => {
    const page = await new NewRender().open(RENDER);
    expect(path()).toBe(`${RENDER}?step=what`);
    expect(page.find<HTMLInputElement>('input[formControlName=endFrame]')!.value).toBe('48');
    await page.type('input[formControlName=name]', 'Final');
    await page.click('.next-step');
    expect(path()).toBe(`${RENDER}?step=quality`);
    TestBed.inject(Location).back();
    await page.settle();
    expect(path()).toBe(`${RENDER}?step=what`);
  });

  it('a step with a mistake is not left forwards, and the address cannot skip it', async () => {
    const page = await new NewRender().open(RENDER);
    await page.type('input[formControlName=name]', '');
    await TestBed.inject(Router).navigateByUrl(`${RENDER}?step=check`);
    await page.settle();
    await page.click('.next-step');
    expect(path()).toBe(`${RENDER}?step=check`);
    expect(page.text('.step-heading')).toBe('What to render');
    expect(page.text('mat-error')).toContain('4 to 40 characters');
  });

  it('goes through to the start, which sends the frames of the scene', async () => {
    const page = await new NewRender().open(RENDER);
    await page.type('input[formControlName=name]', 'Final');
    for (const expected of ['Quality', 'Video', 'Check and start']) {
      await page.click('.next-step');
      expect(page.text('.step-heading')).toBe(expected);
    }
    expect(page.text('.start-render')).toBe('Start rendering 25 frames');
    page.writes();
    await page.click('.start-render');
    expect(page.writes()).toEqual(['POST animations/']);
    expect(path()).toBe('/projects/p1');
  });

  it('only the steps that were shown are done and can be chosen', async () => {
    const page = await new NewRender().open(RENDER);
    const enabled = () => Array.from(page.element.querySelectorAll<HTMLButtonElement>('app-step-list button'))
      .map(button => !button.disabled);
    expect(enabled()).toEqual([true, false, false, false, false]);
    expect(page.element.querySelectorAll('app-step-list li.done').length).toBe(1);
  });

  it('skips the video step for one picture', async () => {
    const page = await new NewRender().open(RENDER);
    await page.click('input[value=single]');
    expect(page.element.querySelectorAll('app-step-list li').length).toBe(4);
  });

  it('keeps what was entered in advanced mode and names what guided does not show', async () => {
    const page = await new NewRender().open(RENDER);
    await page.click('.other-mode');
    await page.type('input[formControlName=name]', 'Final');
    await page.click('.group-machines .open-group');
    await page.click('.group-machines mat-select[formControlName=renderDevice] .mat-mdc-select-trigger');
    Array.from(document.querySelectorAll<HTMLElement>('mat-option')).find(o => o.textContent!.includes('GPU only'))!.click();
    await page.settle();
    await page.click('.other-mode');
    expect(page.find<HTMLInputElement>('input[formControlName=name]')!.value).toBe('Final');
    for (let i = 0; i < 3; i++) await page.click('.next-step');
    expect(page.text('.kept')).toContain('device GPU only');
  });

  it('says beside "Next" what a step still needs', async () => {
    const page = await new NewRender().open(RENDER);
    await page.type('input[formControlName=name]', '');
    await page.type('input[formControlName=endFrame]', '');
    expect(page.text('.needs')).toBe('Still needed: a render name of 4 to 40 characters, the last frame.');
    await page.type('input[formControlName=endFrame]', '-1');
    expect(page.text('.needs')).withContext('#902: said once').toBe('Still needed: a render name of 4 to 40 characters, the last frame.');
    expect(page.find('.next-step')!.getAttribute('aria-describedby')).toBe('guided-needs');
    expect(page.find('#guided-needs')!.getAttribute('role')).toBe('status');
  });

  it('a new render starts with a name no render of the project has', async () => {
    const taken = new NewRender();
    taken.api.answers['projects/p1/renders/'] = {
      count: 2, results: [{ kind: 'animation', id: '1', name: 'Lighthouse' }, { kind: 'single', id: '2', name: 'lighthouse 2' }],
    };
    const page = await taken.open(RENDER);
    expect(page.find<HTMLInputElement>('input[formControlName=name]')!.value).toBe('Lighthouse 3');
  });

  it('a refusal of the server stands at its step', async () => {
    const page = await new NewRender().open(RENDER);
    await page.type('input[formControlName=name]', 'Final');
    for (let i = 0; i < 3; i++) await page.click('.next-step');
    page.api.answers['animations/'] = refusal(400, { name: ['That name is taken.'] });
    await page.click('.start-render');
    expect(page.text('.step-heading')).toBe('What to render');
    expect(page.text('.refusal')).toBe('That name is taken.');
    expect(page.text('mat-error')).toBe('That name is taken.');
  });

  it('a reload restores what was entered', async () => {
    const page = await new NewRender().open(RENDER);
    await page.type('input[formControlName=name]', 'Final');
    await page.type('input[formControlName=endFrame]', '12');
    window.dispatchEvent(new Event('pagehide'));
    TestBed.resetTestingModule();
    const again = await new NewRender().open(RENDER);
    expect(again.find<HTMLInputElement>('input[formControlName=name]')!.value).toBe('Final');
    expect(again.find<HTMLInputElement>('input[formControlName=endFrame]')!.value).toBe('12');
  });

  it('opens in the stored way, and "Always start here" stores the one shown or the other one', async () => {
    const page = await new NewRender().open(RENDER, { username: 'a', is_admin: false, may_send_unreal: false,
      must_change_password: false, new_project_mode: 'advanced' });
    expect(page.find('app-advanced-view')).not.toBeNull();
    const tick = () => page.find<HTMLInputElement>('.always input')!;
    expect(tick().checked).toBeTrue();
    await page.click('.always input');
    expect(page.auth.user!.new_project_mode).toBe('guided');
  });
});

describe('New project (#871)', () => {
  afterEach(() => sessionStorage.clear());

  async function fresh(): Promise<NewRender> {
    const page = new NewRender();
    page.api.answers['assets/'] = sceneAsset();
    return page.open('/projects/new');
  }

  it('names the project after the file, makes it with the upload and follows the version of the scene', async () => {
    const page = await fresh();
    await page.choose('my_light_house.blend');
    expect(page.find<HTMLInputElement>('.project-name')!.value).toBe('my light house');
    page.api.answers['assets/'] = sceneAsset(s45SceneInfo({ saved_with: '4.2' }));
    page.writes();
    await page.click('.send-scene');
    expect(page.writes()).toEqual(['POST projects/', 'POST assets/', 'PATCH projects/p1/']);
    expect(path()).toBe('/projects/new?project=p1');
    expect(page.find('.next-step')).not.toBeNull();
  });

  it('says so when the farm does not have the Blender of the scene', async () => {
    const page = await fresh();
    await page.choose('lighthouse.blend');
    page.api.answers['assets/'] = sceneAsset(s45SceneInfo({ saved_with: '4.1' }));
    await page.click('.send-scene');
    expect(page.text('.version-sentence')).toContain('which this farm does not have; it renders with 4.5');
  });

  it('takes only .blend and .zip, and a name of 4 to 40 characters', async () => {
    const page = await fresh();
    await page.choose('notes.txt');
    expect(page.text('[role=alert]')).toBe('Only .blend or .zip files are accepted');
    await page.choose('ab.blend');
    expect(page.find<HTMLButtonElement>('.send-scene')!.disabled).toBeTrue();
  });

  it('a taken name stands at the name and nothing is uploaded', async () => {
    const page = await fresh();
    await page.choose('lighthouse.blend');
    page.api.answers['projects/'] = refusal(400, { name: ['You have a project of that name.'] });
    page.writes();
    await page.click('.send-scene');
    expect(page.writes()).toEqual(['POST projects/']);
    expect(page.text('mat-error')).toBe('You have a project of that name.');
  });

  it('a scene the manager has no room for is refused before anything is made or sent', async () => {
    const page = await fresh();
    await page.choose('lighthouse.blend');
    page.api.answers['assets/upload-check/'] = refusal(507, { code: 'disk_full', detail: 'Not enough free space.' });
    page.writes();
    await page.click('.send-scene');
    expect(page.writes()).toEqual([]);
    expect(page.text('[role=alert]')).toContain('Not enough free space.');
  });

  it('a refused upload takes the project made for it away again', async () => {
    const page = await fresh();
    await page.choose('lighthouse.blend');
    page.api.answers['assets/'] = refusal(400, { code: 'scene_limit', detail: 'Your scenes would pass the limit.' });
    page.writes();
    await page.click('.send-scene');
    expect(page.writes()).toEqual(['POST projects/', 'POST assets/', 'DELETE projects/p1/']);
    expect(page.text('[role=alert]')).toContain('Your scenes would pass the limit.');
    expect(path()).toBe('/projects/new');
  });

  it('offers to remove the project that stays, and asks first', async () => {
    const page = await fresh();
    await page.choose('lighthouse.blend');
    await page.click('.send-scene');
    expect(page.text('.saved-note')).toContain('If you leave now, it stays.');
    page.writes();
    page.confirm = false;
    await page.click('.remove-project');
    expect(page.writes()).toEqual([]);
    page.confirm = true;
    await page.click('.remove-project');
    expect(page.writes()).toEqual(['DELETE projects/p1/']);
    expect(path()).toBe('/projects');
  });

  it('#902: a project that was left without a scene is not called a new one', async () => {
    const page = new NewRender();
    page.api.answers['assets/'] = [];
    await page.open('/projects/new?project=p1');
    expect(page.text('h1')).toBe('Add a scene');
    page.api.answers['assets/'] = sceneAsset();
    await page.choose('lighthouse.blend');
    page.writes();
    await page.click('.send-scene');
    expect(page.writes()).toEqual(['POST assets/']);
    expect(page.text('h1')).toBe('Add a scene');
  });

  it('says that Unreal projects cannot be made here', async () => {
    const page = await fresh();
    expect(page.text('.unreal-note')).toBe('Unreal projects cannot be made here yet.');
  });

  it('a person without the right to send Unreal work is sent back to the project', async () => {
    const page = new NewRender();
    page.api.answers['projects/p1/'] = { ...(page.api.answers['projects/p1/'] as object), renderer: 'UNREAL' };
    await page.open(RENDER);
    expect(TestBed.inject(Router).url).toBe('/projects/p1');
  });
});

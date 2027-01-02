// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';
import { PERSON_USER } from '../../core/services/auth.fixtures';
import { Asset } from '../../core/services/asset.service';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { SceneInfo } from '../../core/services/scene-info.types';
import { keepEntered } from './entered-values.util';
import { NewRender, sceneAsset } from './new-render-page.harness.spec';
import { RenderForm } from './render-form';
import { chooseSize } from './size-choice.util';

const FAILED = { ...sceneAsset(), scene_status: 'failed', scene_info: null, scene_error: 'Timed out.' };
const field = (name: string) => `input[formControlName=${name}]`;

/** The page with a scene whose read failed; `answer` ends the next read. */
async function failed(url: string, asset: object = FAILED): Promise<{ page: NewRender; answer: Subject<Asset> }> {
  const page = new NewRender();
  const answer = new Subject<Asset>();
  page.api.answers['assets/'] = [asset];
  page.api.answers['assets/1/read-scene/'] = answer;
  await page.open(url, { ...PERSON_USER, new_project_mode: 'advanced' });
  return { page, answer };
}

// While the answer is open the page is never "stable", so these two do not wait for that.
function readAgain(page: NewRender): void {
  page.find('.read-again')!.click();
  page.harness.detectChanges();
}

function enter(page: NewRender, name: string, value: string): void {
  const input = page.find<HTMLInputElement>(field(name))!;
  input.value = value;
  input.dispatchEvent(new Event('input'));
  page.harness.detectChanges();
}

describe('"Read again" after a failed read of the scene (#945)', () => {
  afterEach(() => sessionStorage.clear());

  for (const url of ['/projects/p1/new-render', '/projects/new?project=p1']) {
    it(`keeps what was entered before and during the read, the rest is the scene's: ${url}`, async () => {
      const { page, answer } = await failed(url);
      const value = (name: string) => page.find<HTMLInputElement>(field(name))!.value;
      await page.click('input[value=animation]');
      await page.type(field('startFrame'), '5');
      readAgain(page);
      enter(page, 'name', 'Night shot');
      enter(page, 'frameStep', '3');
      answer.next(sceneAsset());
      answer.complete();
      await page.settle();
      expect(page.text('app-scene-facts')).toContain('CamMain');
      expect(['name', 'startFrame', 'endFrame', 'frameStep'].map(value)).toEqual(['Night shot', '5', '48', '3']);
    });
  }

  it('keeps them also when the page was loaded again before the read', async () => {
    const first = await failed('/projects/p1/new-render');
    await first.page.click('input[value=animation]');
    await first.page.type(field('startFrame'), '5');
    window.dispatchEvent(new Event('pagehide'));
    TestBed.resetTestingModule();
    const { page, answer } = await failed('/projects/p1/new-render');
    readAgain(page);
    answer.next(sceneAsset());
    answer.complete();
    await page.settle();
    expect(page.find<HTMLInputElement>(field('startFrame'))!.value).toBe('5');
    expect(page.find<HTMLInputElement>(field('endFrame'))!.value).toBe('48');
  });

  it('keeps only them when the page was loaded again during the read', async () => {
    const first = await failed('/projects/p1/new-render');
    await first.page.click('input[value=animation]');
    await first.page.type(field('startFrame'), '5');
    readAgain(first.page);
    window.dispatchEvent(new Event('pagehide'));
    TestBed.resetTestingModule();
    const { page } = await failed('/projects/p1/new-render', sceneAsset());
    expect(['startFrame', 'endFrame', 'frameStep'].map(name => page.find<HTMLInputElement>(field(name))!.value))
      .toEqual(['5', '48', '2']);
  });
});

describe('Entries in the form of a scene that was read later (#945)', () => {
  const make = (scene: SceneInfo | null) =>
    new RenderForm({ scene, blenderSeries: '4.5', renderType: scene ? 'animation' : 'single', name: 'Shot' });
  let old: RenderForm;

  beforeEach(() => { old = make(null); });

  function enter(values: Record<string, unknown>): void {
    for (const [name, value] of Object.entries(values)) {
      const control = old.form.get(name)!;
      control.setValue(value);
      control.markAsDirty();
    }
  }

  function read(): RenderForm {
    const model = make(s45SceneInfo());
    keepEntered(model, old);
    return model;
  }

  it('takes everything from the scene when nothing was entered', () => {
    const model = read();
    expect(model.renderType).toBe('animation');
    expect(model.form.getRawValue()).toEqual(make(s45SceneInfo()).form.getRawValue());
  });

  it('takes the scene\'s value for an entry that cannot be right', () => {
    enter({ samples: -5, resolutionX: 1, startFrame: 200 });
    expect(read().form.getRawValue()).toEqual(
      jasmine.objectContaining({ samples: 37, resolutionX: 1280, startFrame: 0, endFrame: 48 }));
  });

  it('keeps a typed size at the scale it was typed for, and takes no part of one with a wrong number', () => {
    enter({ resolutionX: 3000, resolutionY: 2000 });
    expect(read().form.getRawValue()).toEqual(
      jasmine.objectContaining({ resolutionX: 3000, resolutionY: 2000, resolutionPercentage: 100 }));
    enter({ resolutionX: 1 });
    expect(read().form.getRawValue()).toEqual(
      jasmine.objectContaining({ resolutionX: 1280, resolutionY: 720, resolutionPercentage: 50 }));
  });

  it('stays one picture when its frame was typed, also for an animated scene', () => {
    enter({ frame: 12 });
    const model = read();
    expect(model.renderType).toBe('single');
    expect(model.form.controls.frame.value).toBe(12);
  });

  it('keeps a chosen size whole: its 100 % is not the scene\'s scale', () => {
    chooseSize(old, 'uhd4k');
    const { resolutionX, resolutionY } = old.form.getRawValue();
    expect(resolutionX).toBe(3840);
    expect(read().form.getRawValue()).toEqual(jasmine.objectContaining({ resolutionX, resolutionY, resolutionPercentage: 100 }));
  });

  it('shows the scene\'s samples of the engine that was chosen', () => {
    enter({ renderEngine: 'BLENDER_EEVEE_NEXT' });
    expect(read().form.getRawValue()).toEqual(
      jasmine.objectContaining({ renderEngine: 'BLENDER_EEVEE_NEXT', samples: 64 }));
  });

  it('keeps the values of a chosen video preset, and what the page had closed stays closed', () => {
    enter({ generateVideo: true, videoPreset: 'archive' });
    old.form.patchValue({ videoContainer: 'mov', videoCodec: 'prores_ks' });
    old.form.controls.videoCodec.disable();
    const model = read();
    expect(model.form.getRawValue()).toEqual(
      jasmine.objectContaining({ generateVideo: true, videoPreset: 'archive', videoContainer: 'mov', videoCodec: 'prores_ks' }));
    expect(model.form.controls.videoCodec.disabled).toBeTrue();
  });
});

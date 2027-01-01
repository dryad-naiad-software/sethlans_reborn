// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { MatSnackBar } from '@angular/material/snack-bar';
import { Asset } from '../../core/services/asset.service';
import { blenderAssetFixture, unrealAssetFixture } from '../../core/services/asset.fixtures';
import { PERSON_USER } from '../../core/services/auth.fixtures';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { projectRow } from '../../shared/project-card/project-card.fixtures';
import { refusal } from '../project-page/fake-api.fixtures';
import { job, render } from '../project-page/project-page.fixtures';
import { ProjectPage, UNREAL } from './project-detail.harness.spec';
import { shot, version } from './sequence.fixtures';

const scene = (overrides: Partial<Asset> = {}): Asset =>
  blenderAssetFixture(projectRow('P'), { scene_status: 'ready', scene_info: s45SceneInfo(), ...overrides });
const ARCHIVE = unrealAssetFixture(projectRow('P'));
const TICKED = { ...PERSON_USER, may_send_unreal: true };

describe('A new render from the project page (#869)', () => {
  const PAGE = ['/projects', 'p1', 'new-render'];

  it('#871: without renders one sentence and a button lead to the page of a new render', () => {
    const page = new ProjectPage([], [scene()]);
    expect(page.text('.nothing')).toContain('Nothing was rendered yet.');
    page.click('.first-render');
    expect(page.navigate).toHaveBeenCalledOnceWith(PAGE, { queryParams: {} });
  });

  it('a render can be sent again with changes: its page is told which render to start from (#871)', () => {
    const single = render({ kind: 'single', id: '7', unit: 'image', state: 'done', done: 1, total: 1 });
    const page = new ProjectPage([], [scene()]);
    page.api.answers['jobs/7/'] = job({ id: 7 });
    page.renders([single]);
    page.refresh();
    expect(page.menu('app-top-render .more-button')[0]).toBe('Render again with changes');
    page.click('.extra');
    expect(page.navigate).toHaveBeenCalledOnceWith(PAGE, { queryParams: { from: 'single-7' } });
    expect(page.dialog).not.toHaveBeenCalled();
  });

  it('a render of an Unreal project does not offer that: the form is for Blender', () => {
    const page = new ProjectPage([], [ARCHIVE], UNREAL);
    page.renders([render()]);
    page.refresh();
    expect(page.menu('app-top-render .more-button')).toEqual(['Change priority', 'Delete']);
  });

  it('a scene whose file is not chosen asks for it by itself and allows no render until then', () => {
    const page = new ProjectPage([], [scene({ scene_status: 'choose', scene_info: null, blend_candidates: ['a.blend', 'b.blend'] })]);
    expect(page.find<HTMLButtonElement>('.new-render')!.disabled).toBeTrue();
    expect(page.text('app-project-about')).toContain('Choose the scene to render');
    page.api.answers['assets/1/choose-blend/'] = scene();
    page.click('app-scene-read-panel input[type=radio]');
    page.click('.use-blend');
    expect(page.find<HTMLButtonElement>('.new-render')!.disabled).toBeFalse();
    expect(page.find('app-project-about')).toBeNull();
  });

  it('#902: a project left without a scene says so and leads to the page that adds one', () => {
    const page = new ProjectPage([], []);
    expect(page.text('.nothing')).toContain('This project has no scene yet.');
    expect(page.find('.add-scene')!.getAttribute('href')).toBe('/projects/new?project=p1');
    expect(page.find('.new-render') ?? page.find('.first-render')).toBeNull();
  });
  it('#902: an Unreal project gets its files from the editor, and no scene here', () => {
    expect(new ProjectPage([], [], UNREAL).find('.add-scene')).toBeNull();
  });
  for (const [status, told] of [[400, 0], [404, 0], [503, 1]]) {
    it(`#902: scenes refused with ${status} are ${told ? '' : 'not '}told as a fault, and never as no scene`, () => {
      const open = spyOn(MatSnackBar.prototype, 'open');
      const page = new ProjectPage([], refusal(status, null) as never);
      expect(open).toHaveBeenCalledTimes(told);
      expect(page.find('.add-scene')).toBeNull();
    });
  }
  it('#902: a scene that could not be read is not asked to be chosen', () => {
    const page = new ProjectPage([], [scene({ scene_status: 'failed', scene_info: null, scene_error: 'Not a Blender file.' })]);
    expect(page.text('.nothing')).toContain('The scene could not be read.');
    expect(page.find('.other-project')!.getAttribute('href')).toBe('/projects/new');
    expect(page.find('.first-render')).toBeNull();
  });
  it('a scene that needs nothing stays behind "Scene details"', () => {
    expect(new ProjectPage([render()], [scene()]).find('app-project-about')).toBeNull();
  });
  it('names the files outside the folder of the scene', () => {
    const outside = [{ path: 'D:/<b>wood</b>.png', kind: 'image' as const, reason: 'outside' }];
    const page = new ProjectPage([render()], [scene({ scene_info: s45SceneInfo({ outside_files: outside }) })]);
    expect(page.text('app-project-about')).toContain('names files outside its folder');
    expect(page.text('.outside li')).toContain('D:/<b>wood</b>.png');
  });

  it('an Unreal project offers "Render sequence", and to a person only with the right to send Unreal work', () => {
    const page = new ProjectPage([], [ARCHIVE], UNREAL, TICKED);
    expect(page.text('.new-render')).toBe('Render sequence');
    page.click('.new-render');
    expect(page.navigate).toHaveBeenCalledOnceWith(PAGE, { queryParams: {} });
  });
  it('a person without that right has no such button', () => {
    const page = new ProjectPage([], [ARCHIVE], UNREAL, PERSON_USER);
    expect(page.find('.new-render') ?? page.find('.first-render')).toBeNull();
  });

  it('#880: a new version of one shot leads to the page, told which version and shot', () => {
    const sequence = render({ kind: 'sequence', id: '7', unit: 'shots', state: 'done', done: 1, total: 1 });
    const page = new ProjectPage([], [ARCHIVE], UNREAL);
    page.api.answers['sequence-submissions/7/'] = version({ shots: [shot({ name: 'sh020' })] });
    page.renders([sequence]);
    page.refresh();
    page.click('[data-panel=shots]');
    page.click('.new-version');
    expect(page.navigate).toHaveBeenCalledOnceWith(PAGE, { queryParams: { version: 7, shot: 'sh020' } });
  });

  it('the shots are read at each refresh only while they are open and something still happens', () => {
    const sequence = render({ kind: 'sequence', id: '7', unit: 'shots', done: 1, total: 4 });
    const page = new ProjectPage([], [ARCHIVE], UNREAL);
    page.api.answers['sequence-submissions/7/'] = version({ status: 'RENDERING', shots: [shot()] });
    page.renders([sequence]);
    page.refresh();
    const reads = (): number => page.api.since().filter(path => path === 'GET sequence-submissions/7/').length;
    reads();
    page.refresh();
    expect(reads()).toBe(0);
    page.click('[data-panel=shots]');
    reads();
    page.refresh();
    expect(reads()).toBe(1);
    page.renders([{ ...sequence, state: 'done', done: 4 }]);
    page.refresh();
    expect(reads()).toBe(1);
    page.refresh();
    expect(reads()).toBe(0);
  });
});

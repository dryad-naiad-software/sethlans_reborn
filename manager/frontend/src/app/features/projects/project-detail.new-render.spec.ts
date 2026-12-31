// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Asset } from '../../core/services/asset.service';
import { blenderAssetFixture, unrealAssetFixture } from '../../core/services/asset.fixtures';
import { PERSON_USER } from '../../core/services/auth.fixtures';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { projectRow } from '../../shared/project-card/project-card.fixtures';
import { job, render } from '../project-page/project-page.fixtures';
import { ProjectPage, UNREAL } from './project-detail.harness.spec';
import { SequenceSubmitDialogComponent } from './sequence-submit-dialog.component';
import { shot, version } from './sequence.fixtures';

const scene = (overrides: Partial<Asset> = {}): Asset =>
  blenderAssetFixture(projectRow('P'), { scene_status: 'ready', scene_info: s45SceneInfo(), ...overrides });
const ARCHIVE = unrealAssetFixture(projectRow('P'));
const TICKED = { ...PERSON_USER, may_send_unreal: true };

describe('A new render from the project page (#869)', () => {
  const opened = (page: ProjectPage) => page.dialog.calls.mostRecent().args;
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
    expect(opened(page)[0]).toBe(SequenceSubmitDialogComponent);
    expect(opened(page)[1]!.data.assets.length).toBe(1);
  });
  it('a person without that right has no such button', () => {
    const page = new ProjectPage([], [ARCHIVE], UNREAL, PERSON_USER);
    expect(page.find('.new-render') ?? page.find('.first-render')).toBeNull();
  });

  it('a new version of one shot opens the sequence dialog with only that shot', () => {
    const sequence = render({ kind: 'sequence', id: '7', unit: 'shots', state: 'done', done: 1, total: 1 });
    const page = new ProjectPage([], [ARCHIVE], UNREAL);
    page.api.answers['sequence-submissions/7/'] = version({ shots: [shot({ name: 'sh020' })] });
    page.renders([sequence]);
    page.refresh();
    page.click('[data-panel=shots]');
    page.click('.new-version');
    const { asset, map, sequence: level, preset } = version();
    expect(opened(page)[1]!.data.prefill).toEqual({ asset, map, sequence: level, preset, shots: ['sh020'] });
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

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { blenderAssetFixture } from '../../core/services/asset.fixtures';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { projectRow } from '../../shared/project-card/project-card.fixtures';
import { refusal } from '../project-page/fake-api.fixtures';
import { job, picture, piece, render } from '../project-page/project-page.fixtures';
import { ProjectPage } from './project-detail.harness.spec';

const SCENE = blenderAssetFixture(projectRow('P'), { scene_status: 'ready', scene_info: s45SceneInfo() });
const FINAL = render();
const TEST = render({ kind: 'single', id: '7', name: 'Colour test', state: 'done', unit: 'image', done: 1, total: 1, actions: ['download', 'delete'] });

describe('The project page (#869)', () => {
  it('shows the project, the render that matters now and the others', () => {
    const page = new ProjectPage([FINAL, TEST], [SCENE]);
    expect(page.text('h1')).toBe('Lighthouse');
    expect(page.text('.subtitle')).toBe('Blender 4.5, scene scene.blend');
    expect(page.text('app-top-render h2')).toBe('Final');
    expect(page.text('app-render-row .name')).toBe('Colour test');
    expect(page.text('.state')).toBe('64% done');
  });

  it('a refresh asks for the project and its renders; the pictures only when more are done', () => {
    const page = new ProjectPage([FINAL, TEST], [SCENE]);
    expect(page.api.since().filter(path => path.includes('pictures'))).toEqual(['GET projects/p1/renders/animation/1/pictures/?limit=12']);
    page.refresh();
    expect(page.api.since()).toEqual(['GET projects/p1/', 'GET projects/p1/renders/?limit=26']);
    page.renders([render({ done: 155 }), TEST]);
    page.refresh();
    expect(page.api.since().at(-1)).toBe('GET projects/p1/renders/animation/1/pictures/?limit=12');
  });

  it('frames, videos and settings are read only when they are opened', () => {
    const page = new ProjectPage([FINAL], [SCENE]);
    page.api.answers['projects/p1/renders/animation/1/pieces/'] = { count: 1, results: [piece(1)] };
    page.api.answers['animations/1/'] = { ...job({ id: 1 }), frames: [], videos: [], frame_step: 1, tiling_config: 'NONE' };
    page.api.since();
    page.click('[data-panel=parts]');
    expect(page.api.since()).toEqual(['GET projects/p1/renders/animation/1/pieces/?limit=25&offset=0']);
    page.click('[data-panel=settings]');
    expect(page.api.since()).toEqual(['GET animations/1/']);
    page.click('[data-panel=videos]');
    expect(page.api.since()).toEqual(['GET animation-videos/?animation=1']);
    expect(page.find('[data-panel=videos]')!.getAttribute('aria-expanded')).toBe('true');
  });

  it('an open panel, a chosen picture and the focus stay through a refresh', () => {
    const page = new ProjectPage([FINAL], [SCENE]);
    page.api.answers['projects/p1/renders/animation/1/pictures/'] = { total: 240, done: 155, pictures: [picture(1), picture(80), picture(155)] };
    page.api.answers['projects/p1/renders/'] = { count: 1, results: [render({ done: 155 })] };
    page.api.answers['projects/p1/renders/animation/1/pieces/'] = { count: 1, results: [piece(1)] };
    page.refresh();
    page.click('.thumb');
    page.click('[data-panel=parts]');
    page.find('[data-panel=parts]')!.focus();
    page.api.answers['projects/p1/renders/'] = { count: 1, results: [render({ done: 156 })] };
    page.refresh();
    expect(page.text('.label')).toBe('Frame 1');
    expect(page.find('app-render-parts')).not.toBeNull();
    expect(document.activeElement).toBe(page.find('[data-panel=parts]'));
  });

  it('a click on a row brings its render to the top and moves the focus there; Back returns', () => {
    const page = new ProjectPage([FINAL, TEST], [SCENE]);
    page.api.answers['jobs/7/'] = job({ id: 7 });
    const link = page.find<HTMLAnchorElement>('app-render-row a.name')!;
    expect(link.getAttribute('href')).toContain('render=single-7');
    link.click();
    page.query.next({ render: 'single-7' });
    page.settle();
    expect(page.text('app-top-render h2')).toBe('Colour test');
    expect(document.activeElement).toBe(page.find('app-top-render h2'));
    page.query.next({});
    page.settle();
    expect(page.text('app-top-render h2')).toBe('Final');
    expect(document.activeElement).toBe(page.find('h1'));
  });

  it('a render the address names but nobody has is said to be gone', () => {
    const page = new ProjectPage([FINAL], [SCENE], {}, undefined, { render: 'animation-99' });
    expect(page.text('.gone')).toContain('no longer exists');
    expect(page.text('app-top-render h2')).toBe('Final');
  });

  it('a single image that waits says where it failed before', () => {
    const page = new ProjectPage([], [SCENE]);
    page.api.answers['jobs/7/'] = job({ id: 7, status: 'QUEUED', failed_on: ['A'], retry_count: 1 });
    page.renders([{ ...TEST, state: 'waiting', done: 0 }]);
    page.refresh();
    expect(page.text('.hint')).toBe('Failed on A. Retry 1 of 2');
  });

  it('a failed render gives its whole reason as text', () => {
    const reason = '<b>Blender stopped</b>: no camera.';
    const page = new ProjectPage([render({ state: 'failed', failed: 2, reason })], [SCENE]);
    expect(page.text('app-render-facts .reason')).toBe(reason);
    expect(page.find('app-render-facts b')).toBeNull();
  });

  it('while the project is paused, the render offers to resume the project', () => {
    const page = new ProjectPage([render({ state: 'paused', actions: ['resume', 'delete'] })], [SCENE], { is_paused: true });
    expect(page.text('.subtitle')).toContain('paused');
    page.api.answers['projects/p1/unpause/'] = projectRow('Lighthouse');
    page.api.since();
    page.click('.resume-project');
    expect(page.api.since()).toEqual(['POST projects/p1/unpause/', 'GET projects/p1/', 'GET projects/p1/renders/?limit=26']);
  });

  it('someone else\'s or a deleted project is not found; a failing server is said and nothing is lost', () => {
    const page = new ProjectPage([FINAL], [SCENE]);
    const project = page.api.answers['projects/p1/'];
    page.api.answers['projects/p1/'] = refusal(503, null);
    page.refresh();
    expect(page.text('.problem')).toContain('could not be read');
    expect(page.text('app-top-render h2')).toBe('Final');
    page.api.answers['projects/p1/'] = project;
    page.refresh();
    expect(page.find('.problem')).toBeNull();
    delete page.api.answers['projects/p1/'];
    page.refresh();
    expect(page.text('h1')).toBe('Project not found');
    expect(page.find('app-top-render')).toBeNull();
  });

  it('an admin sees whose project it is', () => {
    expect(new ProjectPage([], [SCENE], { owner_username: 'ana' }).text('.subtitle')).toContain('by ana');
  });
});

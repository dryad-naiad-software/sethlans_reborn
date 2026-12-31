// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { MatSnackBar } from '@angular/material/snack-bar';
import { blenderAssetFixture } from '../../core/services/asset.fixtures';
import { PERSON_USER } from '../../core/services/auth.fixtures';
import { projectRow } from '../../shared/project-card/project-card.fixtures';
import { measurementKey } from '../../shared/machine-row.fixtures';
import { refusal } from '../project-page/fake-api.fixtures';
import { render } from '../project-page/project-page.fixtures';
import { ProjectPage, UNREAL } from './project-detail.harness.spec';

const SCENE = blenderAssetFixture(projectRow('P'));

describe('The menu of the project page (#869)', () => {
  const said = (): jasmine.Spy => spyOn(MatSnackBar.prototype, 'open');
  const words = (spy: jasmine.Spy): string => spy.calls.mostRecent().args[0];

  it('holds what concerns the whole project', () => {
    expect(new ProjectPage([render()], [SCENE]).menu('app-project-menu .more-button'))
      .toEqual(['Pause project', 'Cancel all open renders', 'Scene details', 'Delete project']);
  });

  it('a person without the right to send Unreal work can pause an Unreal project but not resume it', () => {
    expect(new ProjectPage([], [], { ...UNREAL, is_paused: true }, PERSON_USER).menu('app-project-menu .more-button'))
      .toEqual(['Cancel all open renders', 'Project details', 'Delete project']);
  });

  it('cancels all after a question, says how much, and reads again', () => {
    const page = new ProjectPage([render()], [SCENE]);
    const spy = said();
    page.api.answers['projects/p1/cancel_all_jobs/'] = { canceled: 86 };
    page.menu('app-project-menu .more-button');
    page.click('.cancel-all');
    page.api.since();
    page.closed.next(true);
    page.settle();
    expect(page.api.since()).toEqual(['POST projects/p1/cancel_all_jobs/', 'GET projects/p1/', 'GET projects/p1/renders/?limit=26']);
    expect(words(spy)).toBe('Canceled 86 parts');
  });

  it('there is nothing to cancel when nothing is open', () => {
    const page = new ProjectPage([render({ state: 'done' })], [SCENE]);
    page.menu('app-project-menu .more-button');
    expect(document.querySelector<HTMLButtonElement>('.cancel-all')!.disabled).toBeTrue();
  });

  it('of an Unreal project it can always be asked for: shots may still be being read', () => {
    const page = new ProjectPage([], [], UNREAL);
    page.menu('app-project-menu .more-button');
    expect(document.querySelector<HTMLButtonElement>('.cancel-all')!.disabled).toBeFalse();
  });

  it('deletes after a question and leaves; a refusal shows the server\'s text and stays', () => {
    const page = new ProjectPage([render()], [SCENE]);
    const spy = said();
    page.api.answers['projects/p1/'] = refusal(409, { error: 'A file of this project is still being built.' });
    page.menu('app-project-menu .more-button');
    page.click('.delete');
    page.closed.next(true);
    expect(words(spy)).toBe('A file of this project is still being built.');
    expect(page.navigate).not.toHaveBeenCalled();
    page.api.answers['projects/p1/'] = {};
    page.click('app-project-menu .more-button');
    page.click('.delete');
    page.closed.next(true);
    expect(page.navigate).toHaveBeenCalledWith(['/projects']);
  });

  it('the details of an Unreal project hold its build and its memory tests', async () => {
    const page = new ProjectPage([], [], { ...UNREAL, unreal_measurement: { keys: [measurementKey()] } as never });
    expect(page.find('app-unreal-measurement-keys')).toBeNull();
    page.menu('app-project-menu .more-button');
    page.click('.about');
    await new Promise(resolve => setTimeout(resolve, 50));
    page.settle();
    expect(page.text('app-project-about')).toContain('Unreal 5.8.4-58902052');
    expect(page.text('app-unreal-measurement-keys')).toContain('Memory tests');
    expect(document.activeElement).toBe(page.find('app-project-about h2'));
  });
});

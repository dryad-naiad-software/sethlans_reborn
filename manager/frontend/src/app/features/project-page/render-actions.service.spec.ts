// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { of } from 'rxjs';
import { ProjectRender, RenderAction } from '../../core/services/project-renders.service';
import { shot, version } from '../projects/sequence.fixtures';
import { render } from './project-page.fixtures';
import { RenderActionsService } from './render-actions.service';

describe('What can be done with a render (#869)', () => {
  let http: HttpTestingController;
  let answer: unknown;
  let asked: jasmine.Spy;
  let said: jasmine.Spy;
  let reload: jasmine.Spy;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
    answer = true;
    asked = spyOn(TestBed.inject(MatDialog), 'open').and.callFake((() => ({ afterClosed: () => of(answer) })) as never);
    said = spyOn(TestBed.inject(MatSnackBar), 'open');
    reload = jasmine.createSpy('reload');
  });
  afterEach(() => http.verify());

  const run = (action: RenderAction, target: ProjectRender): void => {
    TestBed.inject(RenderActionsService).run(action, target, 'p1').subscribe(reload);
  };
  const lastWords = (): string => said.calls.mostRecent().args[0];

  const routes: [ProjectRender['kind'], RenderAction, string, string][] = [
    ['animation', 'pause', 'POST', 'animations/1/pause/'], ['animation', 'resume', 'POST', 'animations/1/unpause/'],
    ['animation', 'retry', 'POST', 'animations/1/requeue/'], ['animation', 'retry_assembly', 'POST', 'animations/1/retry-assembly/'],
    ['animation', 'cancel', 'POST', 'animations/1/cancel/'], ['tiled', 'cancel', 'POST', 'tiled-jobs/1/cancel/'],
    ['animation', 'delete', 'DELETE', 'animations/1/'],
    ['tiled', 'pause', 'POST', 'tiled-jobs/1/pause/'], ['tiled', 'resume', 'POST', 'tiled-jobs/1/unpause/'],
    ['tiled', 'retry', 'POST', 'tiled-jobs/1/requeue/'], ['tiled', 'retry_assembly', 'POST', 'tiled-jobs/1/retry-assembly/'],
    ['tiled', 'delete', 'DELETE', 'tiled-jobs/1/'],
    ['single', 'pause', 'POST', 'jobs/1/pause/'], ['single', 'resume', 'POST', 'jobs/1/unpause/'],
    ['single', 'retry', 'POST', 'jobs/1/requeue/'], ['single', 'cancel', 'POST', 'jobs/1/cancel/'],
    ['single', 'delete', 'DELETE', 'jobs/1/'],
    ['sequence', 'cancel', 'POST', 'sequence-submissions/1/cancel/'], ['sequence', 'delete', 'DELETE', 'sequence-submissions/1/'],
  ];
  for (const [kind, action, method, path] of routes) {
    it(`${action} of a ${kind} render calls its own route, then the page reads again`, () => {
      run(action, render({ kind }));
      http.expectOne({ method, url: `/api/${path}` }).flush({});
      expect(reload).toHaveBeenCalledTimes(1);
    });
  }

  for (const [kind, path] of [['animation', 'animations'], ['tiled', 'tiled-jobs'], ['single', 'jobs'], ['sequence', 'sequence-submissions']] as const) {
    it(`sets the priority of a ${kind} render from the dialog, also Low`, () => {
      answer = 0;
      run('priority', render({ kind, priority: 2 }));
      expect(asked.calls.mostRecent().args[1]).toEqual({ data: { name: 'Final', current: 2 } });
      const request = http.expectOne(`/api/${path}/1/priority/`);
      expect(request.request.body).toEqual({ priority: 0 });
      request.flush({});
      expect(reload).toHaveBeenCalled();
    });
  }

  it('asks before it deletes, and before it stops what renders now; No does nothing', () => {
    answer = false;
    run('delete', render());
    run('cancel', render({ kind: 'single', state: 'rendering' }));
    run('cancel', render({ kind: 'sequence', state: 'waiting' }));
    expect(asked).toHaveBeenCalledTimes(3);
    expect(reload).not.toHaveBeenCalled();
  });

  it('the question says that finished frames stay, and its other button does not say Cancel too', () => {
    run('cancel', render({ state: 'waiting' }));
    http.expectOne('/api/animations/1/cancel/').flush({ canceled: 86 });
    expect(asked.calls.mostRecent().args[1].data).toEqual(jasmine.objectContaining({
      message: 'Cancel "Final"? What renders now is stopped. Finished frames stay.', dismissText: 'Keep it going',
    }));
  });

  it('trying a canceled render again renders what is missing', () => {
    run('retry', render({ state: 'canceled' }));
    http.expectOne('/api/animations/1/requeue/').flush({ requeued: 86 });
    expect(lastWords()).toBe('Missing parts wait to be rendered again');
  });

  it('a waiting image is canceled and work is paused without a question', () => {
    run('cancel', render({ kind: 'single', state: 'waiting' }));
    http.expectOne('/api/jobs/1/cancel/').flush({});
    expect(asked).not.toHaveBeenCalled();
  });

  it('a refusal shows the server\'s own text and the page reads again', () => {
    const texts: [unknown, string][] = [
      [{ error: 'A video of this animation is still being built.' }, 'A video of this animation is still being built.'],
      [{ detail: 'Only an admin may set High or Urgent.' }, 'Only an admin may set High or Urgent.'],
      ['<html>proxy</html>', 'That did not work. Try again.'],
    ];
    for (const [body, text] of texts) {
      run('delete', render());
      http.expectOne('/api/animations/1/').flush(body as string, { status: 409, statusText: 'Conflict' });
      expect(lastWords()).toBe(text);
    }
    expect(reload).toHaveBeenCalledTimes(3);
  });

  it('a sequence is tried again shot by shot, only the failed and canceled ones', () => {
    run('retry', render({ kind: 'sequence' }));
    http.expectOne('/api/sequence-submissions/1/').flush(version({ shots: [
      shot({ index: 1, status: 'DONE' }), shot({ index: 2, status: 'ERROR' }), shot({ index: 3, status: 'CANCELED' }),
    ] }));
    http.expectOne('/api/sequence-submissions/1/shots/2/rerender/').flush({});
    expect(reload).not.toHaveBeenCalled();
    http.expectOne('/api/sequence-submissions/1/shots/3/rerender/').flush({});
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('a refused shot does not hold up the others; the refusals are told together', () => {
    run('retry', render({ kind: 'sequence' }));
    http.expectOne('/api/sequence-submissions/1/').flush(version({ shots: [
      shot({ index: 1, name: 'sh010', status: 'ERROR' }), shot({ index: 2, name: 'sh020', status: 'ERROR' }),
      shot({ index: 3, name: 'sh030', status: 'ERROR' }),
    ] }));
    const refuse = (index: number): void => http.expectOne(`/api/sequence-submissions/1/shots/${index}/rerender/`)
      .flush({ error: 'It waits already.' }, { status: 409, statusText: 'Conflict' });
    refuse(1);
    http.expectOne('/api/sequence-submissions/1/shots/2/rerender/').flush({});
    refuse(3);
    expect(lastWords()).toBe('2 of 3 shots not tried again. sh010, sh030: It waits already.');
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('downloads are links the browser saves: the frames of an animation or sequence, the picture of a still image', () => {
    const saved: string[] = [];
    spyOn(HTMLAnchorElement.prototype, 'click').and.callFake(function (this: HTMLAnchorElement) {
      if (this.hasAttribute('download')) saved.push(new URL(this.href).pathname);
    });
    run('download', render());
    run('download', render({ kind: 'sequence' }));
    run('download', render({ kind: 'tiled' }));
    http.expectOne('/api/projects/p1/renders/tiled/1/pictures/?limit=1')
      .flush({ total: 1, done: 1, pictures: [{ frame: null, thumbnail: null, image: '/media/x.png' }] });
    expect(saved).toEqual(['/api/animations/1/download/', '/api/sequence-submissions/1/download-frames/', '/media/x.png']);
  });

  it('says so when the picture is gone', () => {
    run('download', render({ kind: 'single' }));
    http.expectOne('/api/projects/p1/renders/single/1/pictures/?limit=1').flush({ total: 1, done: 0, pictures: [] });
    expect(lastWords()).toBe('There is no picture to download.');
  });
});

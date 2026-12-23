// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { environment } from '../../../environments/environment';
import { ProjectParentActionsComponent } from './project-parent-actions.component';
import { ProjectJobActionsComponent } from './project-job-actions.component';
import { JobTableRow, mapAnimationToRow, mapTiledJobToRow } from './project-jobs-table.util';
import { makeAnimation, makeTiledJob } from './project-jobs-table.fixtures';

/** Running a failed image assembly again from the web app (#225). */
describe('ProjectParentActionsComponent retry assembly (#225)', () => {
  const api = environment.apiBaseUrl;
  let auth: AuthStub;
  let http: HttpTestingController;
  let fixture: ComponentFixture<ProjectParentActionsComponent>;

  beforeEach(() => {
    auth = new AuthStub(ADMIN_USER);
    TestBed.configureTestingModule({
      imports: [ProjectParentActionsComponent, NoopAnimationsModule],
      providers: [provideHttpClient(), provideHttpClientTesting(), { provide: AuthService, useValue: auth }],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  const tiled = (reason = 'Tile assembly failed: disk full'): JobTableRow =>
    mapTiledJobToRow(makeTiledJob({ id: 'abc', status: 'ERROR', error_message: reason }));

  const animation = (reason: string): JobTableRow => mapAnimationToRow(makeAnimation({
    id: 7, status: 'ERROR',
    frames: [{
      id: 1, frame_number: 1, status: 'ERROR', error_message: reason,
      output_file: null, thumbnail: null, render_time_seconds: null,
    }],
  }));

  function button(row: JobTableRow): HTMLButtonElement | null {
    fixture = TestBed.createComponent(ProjectParentActionsComponent);
    fixture.componentInstance.row = row;
    fixture.detectChanges();
    return fixture.nativeElement.querySelector('button[aria-label="Retry image assembly"]');
  }

  it('#225: shown to an admin only', () => {
    expect(button(tiled())).not.toBeNull();
    auth.user = PERSON_USER;
    expect(button(tiled())).toBeNull();
  });

  it('#225: hidden unless the failure is an assembly failure', () => {
    expect(button(tiled('1 of 4 tiles did not complete (1 failed).'))).toBeNull();
    expect(button(animation('Render crashed'))).toBeNull();
    expect(button(animation('Frame assembly failed: disk full'))).not.toBeNull();
  });

  it('#225: posts for each type, is disabled meanwhile and then refreshes the row', () => {
    for (const [row, url] of [
      [tiled(), `${api}/tiled-jobs/abc/retry-assembly/`],
      [animation('Frame assembly failed: x'), `${api}/animations/7/retry-assembly/`],
    ] as const) {
      const retry = button(row)!;
      const refreshed = spyOn(fixture.componentInstance.requeued, 'emit');
      retry.click();
      fixture.detectChanges();
      expect(retry.disabled).toBeTrue();
      const request = http.expectOne(url);
      expect(request.request.method).toBe('POST');
      request.flush({ retrying: 1 });
      fixture.detectChanges();
      expect(retry.disabled).toBeFalse();
      expect(refreshed).toHaveBeenCalled();
    }
  });

  it('#225: a 409 shows the server text, any other failure a plain one', () => {
    const retry = button(tiled())!;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const open = spyOn((fixture.componentInstance as any).snackBar, 'open');
    const url = `${api}/tiled-jobs/abc/retry-assembly/`;
    const refusal = 'Not every tile is rendered; requeue the job instead.';

    const refreshed = spyOn(fixture.componentInstance.requeued, 'emit');

    retry.click();
    fixture.detectChanges();
    const request = http.expectOne(url);
    fixture.componentInstance.row = tiled(); // a new row object, as each poll makes
    fixture.detectChanges();
    expect(retry.disabled).toBeTrue();
    request.flush({ error: refusal }, { status: 409, statusText: 'Conflict' });
    fixture.detectChanges();
    expect(retry.disabled).toBeFalse();
    expect(refreshed).toHaveBeenCalled();
    expect(open).toHaveBeenCalledWith(refusal, 'Dismiss', jasmine.any(Object));

    retry.click();
    fixture.detectChanges();
    http.expectOne(url).flush(null, { status: 500, statusText: 'Server Error' });
    expect(open).toHaveBeenCalledWith('Failed to run the assembly again', 'Dismiss', jasmine.any(Object));
  });

  it('#642: a refused requeue shows the server text, any other failure a plain one', () => {
    for (const [row, url] of [
      [tiled(), `${api}/tiled-jobs/abc/requeue/`],
      [animation('Frame assembly failed: x'), `${api}/animations/7/requeue/`],
    ] as const) {
      button(row);
      const requeue: HTMLButtonElement =
        fixture.nativeElement.querySelector('button[aria-label="Requeue failed child jobs"]');
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const snackBar = (fixture.componentInstance as any).snackBar;
      const open: jasmine.Spy = jasmine.isSpy(snackBar.open) ? snackBar.open : spyOn(snackBar, 'open');
      open.calls.reset();
      const refusal = 'A tile of this job was deleted; create the job again.';

      requeue.click();
      http.expectOne(url).flush({ error: refusal }, { status: 409, statusText: 'Conflict' });
      expect(open).withContext(url).toHaveBeenCalledWith(refusal, 'Dismiss', jasmine.any(Object));

      requeue.click();
      http.expectOne(url).flush({ error: 'internal' }, { status: 500, statusText: 'Server Error' });
      expect(open).withContext(url).toHaveBeenCalledWith('Failed to requeue jobs', 'Dismiss', jasmine.any(Object));
    }
  });

  it('#225: the moved pause, resume and requeue buttons still post and reach the job actions outputs', () => {
    for (const [type, id, path] of [['tiled', 'abc', 'tiled-jobs/abc'], ['animation', 7, 'animations/7']] as const) {
      for (const [status, label, action, output] of [
        ['QUEUED', 'Pause all child jobs', 'pause', 'paused'],
        ['QUEUED', 'Resume all child jobs', 'unpause', 'unpaused'],
        ['ERROR', 'Requeue failed child jobs', 'requeue', 'requeued'],
      ] as const) {
        const actions = TestBed.createComponent(ProjectJobActionsComponent);
        actions.componentInstance.row = { ...tiled(), type, id, status };
        actions.detectChanges();
        const forwarded = spyOn(actions.componentInstance[output], 'emit');
        actions.nativeElement.querySelector(`button[aria-label="${label}"]`).click();
        http.expectOne(`${api}/${path}/${action}/`).flush({ [output]: 1 });
        expect(forwarded).withContext(`${type} ${action}`).toHaveBeenCalled();
      }
    }
  });
});

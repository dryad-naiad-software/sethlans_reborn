// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { FakeApi, refusal } from './fake-api.fixtures';
import { job, render } from './project-page.fixtures';
import { RenderPartsComponent } from './render-parts.component';

describe('Every frame of a render (#869)', () => {
  let api: FakeApi;
  let fixture: ComponentFixture<RenderPartsComponent>;

  function open(jobs: unknown, overrides: Parameters<typeof render>[0] = {}, user = ADMIN_USER): HTMLElement {
    api = new FakeApi({ 'jobs/': jobs });
    TestBed.configureTestingModule({ providers: [api.provide(), { provide: AuthService, useValue: new AuthStub(user) }] });
    fixture = TestBed.createComponent(RenderPartsComponent);
    fixture.componentRef.setInput('projectId', 'p1');
    show(overrides);
    return fixture.nativeElement;
  }
  function show(overrides: Parameters<typeof render>[0]): void {
    fixture.componentRef.setInput('render', render(overrides));
    fixture.detectChanges();
    fixture.detectChanges();
  }
  const frame = (number: number, overrides: Parameters<typeof job>[0] = {}) =>
    job({ id: number, name: `Final_Frame_${String(number).padStart(4, '0')}`, start_frame: number, ...overrides });
  const rows = (page: HTMLElement): string[] =>
    Array.from(page.querySelectorAll('tbody tr')).map(row => row.textContent!.replace(/\s+/g, ' ').trim());
  /** The cells of a row, one after the other. */
  const cells = (page: HTMLElement): string[] => Array.from(page.querySelectorAll('tbody tr'))
    .map(row => Array.from(row.children).map(cell => cell.textContent!.trim()).filter(Boolean).join(' | '));

  it('lists the frames in order with state, machine and render time', () => {
    const page = open([frame(2, { status: 'RENDERING', output_file: null, render_time_seconds: null }), frame(1)]);
    expect(cells(page)).toEqual(['Frame 1 | Done | Workstation 1 | 2 min 5 s | Show', 'Frame 2 | Rendering | Workstation 1']);
    expect(api.asked).toEqual(['GET jobs/?animation=1']);
  });

  it('a failed frame says why, as text, and can be tried again', () => {
    const hostile = '<img src=x onerror="window.__xss=1">';
    const page = open([frame(3, { status: 'ERROR', error_message: hostile, output_file: null })]);
    expect(page.querySelector('app-job-error-message')!.textContent).toContain(hostile);
    expect(page.querySelector('app-job-error-message img')).toBeNull();
    const said = spyOn(TestBed.inject(MatSnackBar), 'open');
    const changed = jasmine.createSpy('changed');
    fixture.componentInstance.changed.subscribe(changed);
    api.since();
    api.answers['jobs/3/requeue/'] = refusal(409, { error: 'It renders already.' });
    page.querySelector<HTMLButtonElement>('.again')!.click();
    show({});
    expect(said.calls.mostRecent().args[0]).toBe('It renders already.');
    expect(api.asked).toEqual(['POST jobs/3/requeue/', 'GET jobs/?animation=1']);
    expect(changed).toHaveBeenCalled();
  });

  it('a waiting frame names the machines it failed on before', () => {
    const page = open([frame(1, { status: 'QUEUED', output_file: null, failed_on: ['A', 'B'], retry_count: 2 })]);
    expect(rows(page)[0]).toContain('Failed on A and B. Retry 2 of 2');
  });

  it('a person sees no machine column', () => {
    const page = open([frame(1, { assigned_worker_name: null, assigned_worker_hostname: null })], {}, PERSON_USER);
    expect(page.querySelector('thead')!.textContent).not.toContain('Machine');
  });

  it('shows 25 at a time', () => {
    const page = open(Array.from({ length: 30 }, (_, index) => frame(index + 1)));
    expect(rows(page).length).toBe(25);
    page.querySelector<HTMLButtonElement>('.next')!.click();
    fixture.detectChanges();
    expect(rows(page).length).toBe(5);
    expect(page.querySelector('.pages')!.textContent).toContain('26 to 30 of 30');
  });

  it('asks for the failed ones only when that is ticked, and for the tiles of a tiled image', () => {
    const page = open([], { kind: 'tiled', id: 'abc', unit: 'tiles' });
    page.querySelector<HTMLInputElement>('.only-failed input')!.click();
    fixture.detectChanges();
    fixture.detectChanges();
    expect(api.asked).toEqual(['GET jobs/?tiled_job=abc', 'GET jobs/?status=ERROR&tiled_job=abc']);
    expect(page.textContent).toContain('Nothing failed.');
  });

  it('when only the joining failed, the empty list says that no part did', () => {
    const page = open([], { state: 'failed', failed: 1, reason: 'The tiles of frame 3 could not be joined.' });
    page.querySelector<HTMLInputElement>('.only-failed input')!.click();
    show({ state: 'failed', failed: 1, reason: 'The tiles of frame 3 could not be joined.' });
    expect(page.textContent).toContain('No single part failed; the reason is above.');
  });

  it('after "Try again" the focus goes to the next failed frame, after the last one to "Only failed"', () => {
    const failed = (number: number) => frame(number, { status: 'ERROR', output_file: null });
    const page = open([failed(1), frame(2), failed(3), failed(4)]);
    document.body.append(page);
    const names = (): string | null | undefined => document.activeElement?.getAttribute('aria-label');
    page.querySelectorAll<HTMLButtonElement>('.again')[1].focus();
    api.answers['jobs/'] = [failed(1), frame(2), frame(3), failed(4)];
    show({ failed: 2 });
    TestBed.tick();
    expect(names()).toBe('Try again: Frame 4');
    api.answers['jobs/'] = [frame(1), frame(2), frame(3), frame(4)];
    show({ failed: 0 });
    TestBed.tick();
    expect(document.activeElement).toBe(page.querySelector('.only-failed input'));
  });

  it('is read again only when the render has moved on, or after a failure', () => {
    open([frame(1)]);
    show({ estimated_seconds_left: 5 });
    expect(api.asked.length).toBe(1);
    api.answers['jobs/'] = refusal(503, null);
    show({ done: 155 });
    expect(api.asked.length).toBe(2);
    api.answers['jobs/'] = [frame(1), frame(2)];
    show({ done: 155 });
    show({ done: 155 });
    expect(api.asked.length).toBe(3);
    expect(rows(fixture.nativeElement).length).toBe(2);
  });
});

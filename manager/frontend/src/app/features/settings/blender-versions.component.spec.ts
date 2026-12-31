// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed, discardPeriodicTasks, fakeAsync, tick } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MatDialog } from '@angular/material/dialog';
import { MatSelect } from '@angular/material/select';
import { MatSnackBar } from '@angular/material/snack-bar';
import { By } from '@angular/platform-browser';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { Subject } from 'rxjs';
import { SupportedVersion } from '../../core/services/supported-version.service';
import { BlenderVersionsComponent } from './blender-versions.component';
import { removeText } from './remove-text.util';
import { versionRow } from './versions.fixtures';

const URL = '/api/supported-versions/';
const SERIES_URL = `${URL}available_series/`;
const NEW = versionRow({ id: 2, series: '5.2' });
const OLD = versionRow({ id: 1, series: '4.5', is_default: true });
const PREVIEW = {
  affected_project_count: 2, affected_job_count: 1, warning: 'x', migration_target: { series: '5.2', resolved_version: '5.2.3' },
};

describe('BlenderVersionsComponent (#883)', () => {
  let fixture: ComponentFixture<BlenderVersionsComponent>;
  let http: HttpTestingController;
  let dialog: jasmine.SpyObj<MatDialog>;
  let snack: jasmine.SpyObj<MatSnackBar>;
  let el: HTMLElement;

  beforeEach(() => {
    dialog = jasmine.createSpyObj('MatDialog', ['open']);
    snack = jasmine.createSpyObj('MatSnackBar', ['open']);
    TestBed.configureTestingModule({
      imports: [BlenderVersionsComponent, NoopAnimationsModule],
      providers: [
        provideHttpClient(), provideHttpClientTesting(),
        { provide: MatDialog, useValue: dialog }, { provide: MatSnackBar, useValue: snack },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  function render(rows: SupportedVersion[] = [NEW, OLD], ready = true): void {
    fixture = TestBed.createComponent(BlenderVersionsComponent);
    fixture.detectChanges();
    answerList(rows);
    http.expectOne(SERIES_URL).flush({ series: ready ? ['5.3'] : [], cache_ready: ready });
    fixture.detectChanges();
    el = fixture.nativeElement;
  }

  afterEach(() => http.verify());

  const answerList = (rows: SupportedVersion[]): void => {
    http.expectOne({ url: URL, method: 'GET' }).flush(rows);
    fixture.detectChanges();
  };
  const rows = (): string[] => Array.from(el.querySelectorAll('.version')).map(row => row.textContent!);
  const press = (label: string): void => {
    (el.querySelector(`[aria-label="${label}"]`) as HTMLElement).click();
    fixture.detectChanges();
  };

  it('lists the versions, the oldest first, with the exact version, the date and the default', () => {
    render();
    expect(rows().length).toBe(2);
    expect(rows()[0]).toContain('Blender 4.5');
    expect(rows()[0]).toContain('Default');
    expect(rows()[1]).toContain('5.2.3, added Dec 1, 2026');
    expect(rows()[1]).not.toContain('Default ');
  });

  it('makes another version the default', () => {
    render();
    press('Make Blender 5.2 the default');
    const req = http.expectOne(`${URL}2/`);
    expect(req.request.method).toBe('PATCH');
    expect(req.request.body).toEqual({ is_default: true });
    req.flush({ ...NEW, is_default: true });
    answerList([{ ...NEW, is_default: true }, { ...OLD, is_default: false }]);
    expect(el.querySelector('[aria-label="Make Blender 4.5 the default"]')).not.toBeNull();
  });

  it('asks before removing, with what the server says it changes', () => {
    render();
    const closed = new Subject<boolean>();
    dialog.open.and.returnValue({ afterClosed: () => closed } as never);
    press('Remove Blender 4.5');
    http.expectOne(`${URL}1/`).flush(PREVIEW); // the server's preview: nothing is removed yet
    expect((dialog.open.calls.mostRecent().args[1]!.data as { message: string }).message).toBe(removeText(OLD, PREVIEW));
    closed.next(true);
    http.expectOne(`${URL}1/?confirm=true`).flush({});
    http.expectOne(SERIES_URL).flush({ series: ['4.5', '5.3'], cache_ready: true });
    answerList([{ ...NEW, is_default: true }]);
    expect(rows().length).toBe(1);
    expect(el.querySelector('.remove')).toBeNull(); // the last one stays
  });

  it('says a refusal in the words of the server and reads the list again', () => {
    render();
    press('Remove Blender 4.5');
    http.expectOne(`${URL}1/`).flush({ error: 'Cannot remove the last supported version.' }, { status: 400, statusText: 'x' });
    expect(snack.open.calls.mostRecent().args[0]).toBe('Cannot remove the last supported version.');
    answerList([OLD]);
    expect(dialog.open).not.toHaveBeenCalled();
  });

  it('adds the picked series', () => {
    render();
    fixture.debugElement.query(By.directive(MatSelect)).triggerEventHandler('ngModelChange', '5.3');
    fixture.detectChanges();
    (el.querySelector('.add-version') as HTMLElement).click();
    const req = http.expectOne({ url: URL, method: 'POST' });
    expect(req.request.body).toEqual({ series: '5.3', is_default: false });
    req.flush(versionRow({ id: 3, series: '5.3' }));
    http.expectOne(SERIES_URL).flush({ series: [], cache_ready: true });
    answerList([NEW, OLD, versionRow({ id: 3, series: '5.3' })]);
    expect(rows().length).toBe(3);
    expect(el.querySelector('.hint')!.textContent).toContain("check the manager's internet connection");
  });

  it('asks again while the manager is still fetching the list of versions', fakeAsync(() => {
    render([OLD], false);
    expect(el.querySelector('.hint')!.textContent).toContain('is being fetched');
    tick(3000);
    http.expectOne(SERIES_URL).flush({ series: ['5.3'], cache_ready: true });
    fixture.detectChanges();
    tick(3000);
    http.expectNone(SERIES_URL);
    expect(el.querySelector('.hint')!.textContent).toContain('newest version of the series');
    discardPeriodicTasks();
  }));

  it('leaves the keyboard at "Add a version" when "Try again" has done its work', async () => {
    render();
    fixture = TestBed.createComponent(BlenderVersionsComponent);
    fixture.detectChanges();
    answerList([OLD]);
    http.expectOne(SERIES_URL).flush(null, { status: 500, statusText: 'x' });
    fixture.detectChanges();
    el = fixture.nativeElement;
    document.body.appendChild(el);
    const again = el.querySelector('app-add-version .again') as HTMLElement;
    again.focus();
    again.click();
    fixture.detectChanges();
    expect(document.activeElement).toBe(again);
    http.expectOne(SERIES_URL).flush({ series: ['5.3'], cache_ready: true });
    fixture.detectChanges();
    await fixture.whenStable();
    expect(document.activeElement).toBe(el.querySelector('app-add-version h2'));
  });

  it('says in plain words what a removal changes', () => {
    expect(removeText(OLD, PREVIEW)).toBe('2 projects move to Blender 5.2 (5.2.3). Their pictures may look different, because Blender '
      + 'itself differs. 1 render or piece was set to it and then follows its project. Blender 5.2 becomes the default.');
    expect(removeText(NEW, { ...PREVIEW, affected_project_count: 0, affected_job_count: 0 })).toBe('No project uses it.');
  });
});

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Clipboard } from '@angular/cdk/clipboard';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { ActivatedRoute } from '@angular/router';
import { Observable, of, throwError } from 'rxjs';
import { ManagerSummary, ManagerSummaryService } from '../../core/services/manager-summary.service';
import { EnrollmentKeyPanelComponent } from './enrollment-key-panel.component';

const SUMMARY: ManagerSummary = {
  manager_url: 'https://manager:8080', admin_username: 'admin',
  enrollment_key: 'AAAA-BBBB-CCCC-DDDD', cert_fingerprint: 'AB:CD',
};

describe('EnrollmentKeyPanelComponent', () => {
  let service: jasmine.SpyObj<ManagerSummaryService>;
  let clipboard: jasmine.SpyObj<Clipboard>;
  let snack: jasmine.SpyObj<MatSnackBar>;
  let fixture: ComponentFixture<EnrollmentKeyPanelComponent>;
  let removed: number;

  async function render(fragment: string | null = null, answer: Observable<ManagerSummary> = of(SUMMARY)): Promise<void> {
    service = jasmine.createSpyObj('ManagerSummaryService', ['get', 'regenerateKey']);
    service.get.and.returnValue(answer);
    clipboard = jasmine.createSpyObj('Clipboard', ['copy']);
    snack = jasmine.createSpyObj('MatSnackBar', ['open']);
    await TestBed.configureTestingModule({
      imports: [EnrollmentKeyPanelComponent, NoopAnimationsModule],
      providers: [
        { provide: ManagerSummaryService, useValue: service },
        { provide: Clipboard, useValue: clipboard },
        { provide: ActivatedRoute, useValue: { snapshot: { fragment } } },
        { provide: MatSnackBar, useValue: snack },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(EnrollmentKeyPanelComponent);
    removed = 0;
    fixture.componentInstance.pendingRemoved.subscribe(() => removed++);
    fixture.detectChanges();
  }

  const el = (): HTMLElement => fixture.nativeElement as HTMLElement;
  const confirmWith = (answer: { removePending: boolean } | null): void => {
    spyOn(TestBed.inject(MatDialog), 'open').and.returnValue({ afterClosed: () => of(answer) } as never);
  };

  it('WM-KEY-1: shows the key, address and fingerprint with a Copy button', async () => {
    await render();
    expect(el().querySelector('.key')!.textContent).toBe(SUMMARY.enrollment_key);
    expect(el().querySelector('.manager-url')!.textContent).toBe(SUMMARY.manager_url);
    expect(el().querySelector('.fingerprint')!.textContent).toBe(SUMMARY.cert_fingerprint);
    clipboard.copy.and.returnValue(true);
    (el().querySelector('.copy-btn') as HTMLButtonElement).click();
    expect(clipboard.copy).toHaveBeenCalledWith(SUMMARY.enrollment_key);
  });

  it('WM-KEY-3: opening the page with #add-worker scrolls the panel into view', async () => {
    const scroll = spyOn(Element.prototype, 'scrollIntoView');
    await render('add-worker');
    await fixture.whenStable();
    expect(scroll).toHaveBeenCalled();
  });

  it('WM-KEY-3: without the fragment the page does not scroll', async () => {
    const scroll = spyOn(Element.prototype, 'scrollIntoView');
    await render();
    await fixture.whenStable();
    expect(scroll).not.toHaveBeenCalled();
  });

  it('#878: says so when the key could not be loaded, and can be closed', async () => {
    await render(null, throwError(() => new Error('500')));
    expect(el().querySelector('[role=alert]')!.textContent).toContain('Could not load the enrollment key.');
    let closed = 0;
    fixture.componentInstance.closed.subscribe(() => closed++);
    (el().querySelector('.close-btn') as HTMLButtonElement).click();
    expect(closed).toBe(1);
  });

  it('WM-ADM-4, WM-KEY-1: Regenerate sends the checkbox choice, shows the new key and reloads when pending workers went', async () => {
    await render();
    service.regenerateKey.and.returnValue(of({ enrollment_key: 'NEW1-NEW2-NEW3-NEW4', removed_pending: 2 }));
    confirmWith({ removePending: true });
    (el().querySelector('.regenerate-btn') as HTMLButtonElement).click();
    fixture.detectChanges();
    expect(service.regenerateKey).toHaveBeenCalledWith(true);
    expect(el().querySelector('.key')!.textContent).toBe('NEW1-NEW2-NEW3-NEW4');
    expect(removed).toBe(1);
  });

  it('WM-KEY-1: cancelling the confirm rotates nothing', async () => {
    await render();
    confirmWith(null);
    (el().querySelector('.regenerate-btn') as HTMLButtonElement).click();
    expect(service.regenerateKey).not.toHaveBeenCalled();
  });

  it('WM-KEY-1: a failed Regenerate says so and keeps the old key', async () => {
    await render();
    service.regenerateKey.and.returnValue(throwError(() => new Error('500')));
    confirmWith({ removePending: false });
    (el().querySelector('.regenerate-btn') as HTMLButtonElement).click();
    fixture.detectChanges();
    expect(snack.open).toHaveBeenCalled();
    expect(el().querySelector('.key')!.textContent).toBe(SUMMARY.enrollment_key);
  });
});

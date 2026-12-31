// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatDialog } from '@angular/material/dialog';
import { RegenerateKeyDialogComponent } from './regenerate-key-dialog.component';

describe('RegenerateKeyDialogComponent', () => {
  it('WM-KEY-1, WM-ADM-4: says machines that joined keep working and offers the remove-pending checkbox, off by default', async () => {
    await TestBed.configureTestingModule({
      imports: [RegenerateKeyDialogComponent, NoopAnimationsModule],
    }).compileComponents();
    const ref = TestBed.inject(MatDialog).open(RegenerateKeyDialogComponent);
    ref.afterClosed().subscribe();
    const body = (ref.componentInstance as RegenerateKeyDialogComponent).removePending;
    const el = document.querySelector('app-regenerate-key-dialog') as HTMLElement;
    expect(body).toBeFalse();
    expect(el.textContent).toContain('Machines that already joined keep working. New machines need the new key.');
    expect(el.textContent).toContain('Also remove the machines waiting to join');
    ref.close();
  });
});

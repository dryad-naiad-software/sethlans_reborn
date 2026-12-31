// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatDialogModule } from '@angular/material/dialog';

/** Confirms a new enrollment key (WM-KEY-1); closes with the "remove pending" choice, or `null` on cancel. */
@Component({
  selector: 'app-regenerate-key-dialog',
  standalone: true,
  imports: [FormsModule, MatButtonModule, MatCheckboxModule, MatDialogModule],
  template: `
    <h2 mat-dialog-title>Make a new enrollment key</h2>
    <mat-dialog-content>
      <p>Machines that already joined keep working. New machines need the new key.</p>
      <mat-checkbox class="remove-pending" [(ngModel)]="removePending">
        Also remove the machines waiting to join
      </mat-checkbox>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button type="button" [mat-dialog-close]="null">Cancel</button>
      <button mat-raised-button color="warn" type="button" class="confirm-btn"
              [mat-dialog-close]="{ removePending }">Make a new key</button>
    </mat-dialog-actions>
  `,
})
export class RegenerateKeyDialogComponent {
  removePending = false;
}

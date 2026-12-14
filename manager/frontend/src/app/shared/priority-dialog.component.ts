// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject } from '@angular/core';
import { FormControl } from '@angular/forms';
import { MAT_DIALOG_DATA, MatDialogModule } from '@angular/material/dialog';
import { MatButtonModule } from '@angular/material/button';
import { JobPriority } from '../core/services/priority.util';
import { PrioritySelectComponent } from './priority-select.component';

export interface PriorityDialogData {
  /** What the dialog is for, e.g. the name of the job. */
  name: string;
  current: JobPriority;
}

/** A small dialog with the priority select; closes with the chosen priority, or nothing on Cancel. */
@Component({
  selector: 'app-priority-dialog',
  standalone: true,
  imports: [MatDialogModule, MatButtonModule, PrioritySelectComponent],
  template: `
    <h2 mat-dialog-title>Priority</h2>
    <mat-dialog-content>
      <p>{{ data.name }}</p>
      <app-priority-select [control]="control" />
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button [mat-dialog-close]="null" type="button">Cancel</button>
      <button mat-raised-button color="primary" type="button" class="set-priority"
              [mat-dialog-close]="control.value">Set</button>
    </mat-dialog-actions>
  `,
})
export class PriorityDialogComponent {
  readonly data = inject<PriorityDialogData>(MAT_DIALOG_DATA);
  readonly control = new FormControl<JobPriority>(this.data.current, { nonNullable: true });
}

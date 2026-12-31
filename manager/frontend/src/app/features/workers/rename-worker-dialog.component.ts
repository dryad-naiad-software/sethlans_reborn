// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject } from '@angular/core';
import { HttpErrorResponse } from '@angular/common/http';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { Worker, WorkerService } from '../../core/services/worker.service';
import { actionErrorText } from './worker-cards.util';

/** Renames one worker (WM-NM-7); the server's 400 and 409 texts show in the dialog, which stays open. */
@Component({
  selector: 'app-rename-worker-dialog',
  standalone: true,
  imports: [FormsModule, MatButtonModule, MatDialogModule, MatFormFieldModule, MatInputModule],
  template: `
    <h2 mat-dialog-title>Rename machine</h2>
    <mat-dialog-content>
      <mat-form-field class="name-field">
        <mat-label>Name</mat-label>
        <input matInput name="name" [(ngModel)]="name" maxlength="63" (keydown.enter)="save()" />
      </mat-form-field>
      @if (error) {
        <p class="rename-error" role="alert">{{ error }}</p>
      }
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button type="button" class="cancel-btn" [mat-dialog-close]="null">Cancel</button>
      <button mat-raised-button color="primary" type="button" class="save-btn"
              [disabled]="saving || !name.trim()" (click)="save()">Save</button>
    </mat-dialog-actions>
  `,
  styles: [`
    .name-field { width: 100%; }
    .rename-error { color: var(--bad); margin: 0; }
  `],
})
export class RenameWorkerDialogComponent {
  private readonly service = inject(WorkerService);
  private readonly ref = inject<MatDialogRef<RenameWorkerDialogComponent, Worker | null>>(MatDialogRef);
  private readonly worker = inject<Worker>(MAT_DIALOG_DATA);

  name = this.worker.name;
  error = '';
  saving = false;

  save(): void {
    if (this.saving || !this.name.trim()) return;
    this.saving = true;
    this.error = '';
    this.service.rename(this.worker.uuid, this.name.trim()).subscribe({
      next: answer => this.ref.close(answer),
      error: (err: HttpErrorResponse) => {
        this.saving = false;
        this.error = actionErrorText(err.status, err.error);
      },
    });
  }
}

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject, signal } from '@angular/core';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AnimationService } from '../../core/services/animation.service';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { RenderForm } from './render-form';
import { Refusal, placeRefusal } from './render-form.summary';

/** Sends a new render, and says what the manager answered. */
@Injectable()
export class RenderStarter {
  private readonly api = {
    jobs: inject(JobService), tiled: inject(TiledJobService), animations: inject(AnimationService),
  };
  private readonly snackBar = inject(MatSnackBar);
  readonly submitting = signal(false);
  readonly refusal = signal<Refusal | null>(null);

  start(model: RenderForm, projectId: string, assetId: number, done: (name: string) => void, refused?: (refusal: Refusal) => void): void {
    if (model.form.invalid || this.submitting()) return;
    this.submitting.set(true);
    this.refusal.set(null);
    model.create(this.api, projectId, assetId).subscribe({
      next: answer => {
        this.submitting.set(false);
        this.snackBar.open(`Created "${answer.name}"`, 'Dismiss', { duration: 3000 });
        done(answer.name);
      },
      error: (err: { error?: Record<string, unknown> }) => {
        this.submitting.set(false);
        const refusal = placeRefusal(err.error);
        if (err.error?.['name']) model.refuseName(refusal.message);
        this.refusal.set(refusal);
        this.snackBar.open(refusal.message, 'Dismiss', { duration: 5000 });
        refused?.(refusal);
      },
    });
  }
}

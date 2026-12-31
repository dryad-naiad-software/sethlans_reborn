// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject, signal } from '@angular/core';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Subscription, filter, merge, startWith, take } from 'rxjs';
import { AnimationService } from '../../core/services/animation.service';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { RenderForm } from './render-form';
import { Refusal, placeRefusal, refusedFields } from './render-form.summary';

/** Sends a new render, and says what the manager answered. */
@Injectable()
export class RenderStarter {
  private readonly api = {
    jobs: inject(JobService), tiled: inject(TiledJobService), animations: inject(AnimationService),
  };
  private readonly snackBar = inject(MatSnackBar);
  readonly submitting = signal(false);
  readonly refusal = signal<Refusal | null>(null);
  private outdated?: Subscription;

  start(model: RenderForm, projectId: string, assetId: number, done: (name: string) => void, refused?: (refusal: Refusal) => void): void {
    if (model.form.invalid || this.submitting()) return;
    this.submitting.set(true);
    this.refusal.set(null);
    this.outdated?.unsubscribe();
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
        this.clearOnChange(model, refusedFields(err.error, refusal.group));
        this.snackBar.open(refusal.message, 'Dismiss', { duration: 5000 });
        refused?.(refusal);
      },
    });
  }

  /** The text goes when a field it is about gets another value. */
  private clearOnChange(model: RenderForm, names: readonly string[]): void {
    const changes = names.map(name => {
      const control = model.form.get(name)!;
      const refused: unknown = control.value;
      return control.valueChanges.pipe(startWith(refused), filter(value => value !== refused));
    });
    this.outdated = merge(...changes).pipe(take(1)).subscribe(() => this.refusal.set(null));
  }
}

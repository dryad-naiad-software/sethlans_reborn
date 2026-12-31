// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject } from '@angular/core';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { MatSnackBarModule } from '@angular/material/snack-bar';
import { FFmpegStatusService } from '../../core/services/ffmpeg-status.service';
import { JobCreateDialogData, RenderType } from '../projects/job-create-form.types';
import { AdvancedViewComponent } from './advanced-view.component';
import { RenderForm } from './render-form';
import { RenderStarter } from './render-starter.service';

/**
 * The render's form for specs: every group of the advanced page open, over one
 * `RenderForm` built from the given scene and earlier values.
 */
@Component({
  selector: 'app-render-form-harness',
  standalone: true,
  imports: [AdvancedViewComponent, MatSnackBarModule],
  providers: [RenderStarter],
  template: `
    <app-advanced-view [model]="model" [openAll]="true" [submitting]="submitting" [refusal]="starter.refusal()"
      (start)="onSubmit()" />
  `,
})
export class RenderFormHarness {
  private readonly data: JobCreateDialogData = inject(MAT_DIALOG_DATA);
  private readonly dialogRef = inject(MatDialogRef);
  readonly starter = inject(RenderStarter);
  readonly videoAssemblyReady = inject(FFmpegStatusService).videoAssemblyReady;
  readonly model = new RenderForm({
    scene: this.data.sceneInfo ?? null, blenderSeries: this.data.blenderSeries ?? null, prefill: this.data.prefill,
    renderType: this.data.prefill?.renderType ?? 'single',
  });
  readonly form = this.model.form;

  get renderType(): RenderType { return this.model.renderType; }
  set renderType(type: RenderType) { this.model.renderType = type; }
  get submitting(): boolean { return this.starter.submitting(); }

  onRenderTypeChange(): void { this.model.onRenderTypeChange(); }
  onEngineChange(): void { this.model.onEngineChange(); }

  onSubmit(): void {
    this.starter.start(this.model, this.data.projectId, this.data.assetId, name => this.dialogRef.close(name));
  }
}

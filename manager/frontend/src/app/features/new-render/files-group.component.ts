// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject, input } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ReactiveFormsModule } from '@angular/forms';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { FFmpegStatusService } from '../../core/services/ffmpeg-status.service';
import { VideoOutputSectionComponent } from '../projects/video-output-section.component';
import { RenderForm } from './render-form';

/** Files and video: the file type in advanced, and the video of an animation. */
@Component({
  selector: 'app-files-group',
  standalone: true,
  imports: [ReactiveFormsModule, MatFormFieldModule, MatInputModule, MatSelectModule, VideoOutputSectionComponent],
  template: `
    <form [formGroup]="model().form" (submit)="$event.preventDefault()">
      @if (advanced()) {
        <div class="field-row">
          <mat-form-field><mat-label>Output format</mat-label>
            <mat-select formControlName="outputFormat" (selectionChange)="model().resetFormatIfNeeded()">
              @for (f of model().availableFormats; track f.value) { <mat-option [value]="f.value">{{ f.label }}</mat-option> }
            </mat-select></mat-form-field>
          @if (model().form.controls.outputFormat.value === 'JPEG') {
            <mat-form-field><mat-label>JPEG quality (1-100)</mat-label>
              <input matInput type="number" formControlName="jpegQuality" /></mat-form-field>
          }
          @if (model().form.controls.outputFormat.value?.startsWith('OPEN_EXR')) {
            <mat-form-field><mat-label>Color depth</mat-label>
              <mat-select formControlName="colorDepth">
                <mat-option value="16">Half float (16-bit)</mat-option>
                <mat-option value="32">Full float (32-bit)</mat-option>
              </mat-select></mat-form-field>
          }
        </div>
      }
    </form>
    @if (model().renderType === 'animation') {
      <app-video-output-section [parentForm]="model().form" [outputFormat]="model().form.controls.outputFormat.value ?? ''"
        [assemblyReady]="videoAssemblyReady()" [assemblyLoading]="ffmpegStatus.loading()" />
      @if (model().framerateNote && model().form.controls.generateVideo.value) {
        <p class="hint scene-note" role="note">{{ model().framerateNote }}</p>
      }
    }
  `,
})
export class FilesGroupComponent {
  readonly model = input.required<RenderForm>();
  readonly advanced = input(false);
  protected readonly ffmpegStatus = inject(FFmpegStatusService);
  readonly videoAssemblyReady = this.ffmpegStatus.videoAssemblyReady;

  constructor() {
    this.ffmpegStatus.untilReady().pipe(takeUntilDestroyed()).subscribe({ error: () => undefined });
  }
}

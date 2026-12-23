// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject } from '@angular/core';
import { MAT_DIALOG_DATA, MatDialogRef, MatDialogModule } from '@angular/material/dialog';
import { FormsModule, ReactiveFormsModule, FormGroup, FormControl, Validators } from '@angular/forms';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatRadioModule } from '@angular/material/radio';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { AnimationService, VideoFramerate } from '../../core/services/animation.service';
import { FFmpegStatusService } from '../../core/services/ffmpeg-status.service';
import { CyclesFeatureSet, SceneInfo } from '../../core/services/scene-info.types';
import { blenderHasFeatureSet } from '../../core/services/blender-version.util';
import { RENDER_ENGINES, RENDER_DEVICES, TILING_OPTIONS, ANIMATION_TILING_OPTIONS,
  OUTPUT_FORMATS, TILED_OUTPUT_FORMATS, HDR_FORMATS } from './render-payload.util';
import { buildSingleJobPayload, buildTiledJobPayload, buildAnimationPayload,
  SceneContext } from './job-create-payload.util';
import { FRAME_TOO_HIGH_ERROR, NEGATIVE_FRAME_ERROR, NO_SCENE_NOTICE, SCENE_DEFAULT_HINT,
  sceneSamples, scenePrefill, sceneVideoFramerate, unknownEngineNote } from './scene-prefill.util';
import { EndFrameErrorStateMatcher, FRAME_VALIDATORS, PERCENTAGE_VALIDATORS, RESOLUTION_VALIDATORS,
  frameRangeValidator, numberErrorText, samplesValidators } from './job-create-form.validators';
import { JobPriority, DEFAULT_PRIORITY } from '../../core/services/priority.util';
import { PrioritySelectComponent } from '../../shared/priority-select.component';
import { RenderType, JobCreateDialogData } from './job-create-form.types';
import { parseJobCreateError } from './job-create-form.errors';
import { VideoOutputSectionComponent } from './video-output-section.component';
import { ResolutionInputComponent } from './resolution-input.component';
import { TilingWarningComponent } from './tiling-warning.component';

/** The Cycles feature set choices (SC-FM-2); `SCENE` sends no `cycles.feature_set` key. */
const FEATURE_SETS: { value: CyclesFeatureSet; label: string }[] = [
  { value: 'SCENE', label: "Scene's own" },
  { value: 'SUPPORTED', label: 'Supported' },
  { value: 'EXPERIMENTAL', label: 'Experimental' },
];

/**
 * The create form for single jobs, tiled jobs and animations. With the
 * asset's scene values it opens with the scene's own settings and sends
 * only what the user changed (Blender scenes SC-FM-2, SC-FM-3).
 */
@Component({
  selector: 'app-job-create-form',
  standalone: true,
  imports: [
    FormsModule, ReactiveFormsModule, MatDialogModule, MatFormFieldModule,
    MatInputModule, MatSelectModule, MatRadioModule, TilingWarningComponent,
    MatButtonModule, MatIconModule, MatSnackBarModule, VideoOutputSectionComponent, ResolutionInputComponent,
    PrioritySelectComponent,
  ],
  templateUrl: './job-create-form.component.html',
  styles: [`
    .type-selector { display: flex; gap: 24px; margin-bottom: 16px; }
    .type-selector mat-icon { vertical-align: middle; margin-right: 4px; }
    .render-form { display: flex; flex-direction: column; gap: 8px; }
    .form-row { display: flex; gap: 12px; align-items: baseline; flex-wrap: wrap; }
    .form-row mat-form-field { flex: 1; min-width: 120px; }
    .scene-note { font-size: 13px; margin: 0 0 8px; }
  `],
})
export class JobCreateFormComponent {
  private readonly dialogRef = inject(MatDialogRef<JobCreateFormComponent>);
  private readonly data: JobCreateDialogData = inject(MAT_DIALOG_DATA);
  private readonly jobService = inject(JobService);
  private readonly tiledJobService = inject(TiledJobService);
  private readonly animationService = inject(AnimationService);
  private readonly snackBar = inject(MatSnackBar);
  protected readonly ffmpegStatus = inject(FFmpegStatusService);

  engines = RENDER_ENGINES;
  devices = RENDER_DEVICES;
  tilingOptions = TILING_OPTIONS;
  animTilingOptions = ANIMATION_TILING_OPTIONS;
  readonly featureSets = FEATURE_SETS;
  readonly noSceneNotice = NO_SCENE_NOTICE;
  readonly negativeFrameError = NEGATIVE_FRAME_ERROR;
  readonly frameTooHighError = FRAME_TOO_HIGH_ERROR;
  readonly sceneDefaultHint = SCENE_DEFAULT_HINT;
  readonly numberErrorText = numberErrorText;
  readonly endFrameMatcher = new EndFrameErrorStateMatcher();
  /** The scene's own settings; `null` when there are none (SC-FM-4). */
  readonly scene: SceneInfo | null = this.data.sceneInfo ?? null;
  readonly engineNote = unknownEngineNote(this.scene);
  private readonly framerate = sceneVideoFramerate(this.scene);
  readonly framerateNote = this.framerate.note;
  renderType: RenderType = this.data.prefill?.renderType ?? 'single';
  submitting = false;
  readonly videoAssemblyReady = this.ffmpegStatus.videoAssemblyReady;

  get availableFormats(): typeof OUTPUT_FORMATS {
    if (this.renderType === 'tiled') return TILED_OUTPUT_FORMATS;
    if (this.renderType === 'animation' && this.form?.value.animTilingConfig !== 'NONE') {
      return TILED_OUTPUT_FORMATS;
    }
    return OUTPUT_FORMATS;
  }

  /** A tiled job or a tiled animation: the form shows the final size. */
  get isTiled(): boolean {
    return this.renderType === 'tiled'
      || (this.renderType === 'animation' && this.form.value.animTilingConfig !== 'NONE');
  }

  /** The feature set field: Cycles on a Blender below 5.0 (#244). */
  get featureSetShown(): boolean {
    return this.form.value.renderEngine === 'CYCLES' && blenderHasFeatureSet(this.data.blenderSeries);
  }

  resetFormatIfNeeded(): void {
    const current = this.form.value.outputFormat;
    if (current && !this.availableFormats.some(f => f.value === current)) {
      this.form.patchValue({ outputFormat: 'PNG' });
    }
    if (current && HDR_FORMATS.has(current)) {
      this.form.patchValue({ generateVideo: false });
    }
  }

  private readonly initial = scenePrefill(this.scene, this.data.prefill);

  form = new FormGroup({
    name: new FormControl('', [
      Validators.required, Validators.minLength(4), Validators.maxLength(40),
    ]),
    priority: new FormControl<JobPriority>(DEFAULT_PRIORITY, { nonNullable: true }),
    renderEngine: new FormControl<string | null>(this.initial.renderEngine, Validators.required),
    renderDevice: new FormControl(this.data.prefill?.renderDevice ?? 'ANY', Validators.required),
    // Validators per engine: syncSamplesControl().
    samples: new FormControl<number | null>(this.initial.samples),
    featureSet: new FormControl<CyclesFeatureSet>(this.initial.featureSet),
    resolutionX: new FormControl<number | null>(this.initial.resolutionX, RESOLUTION_VALIDATORS),
    resolutionY: new FormControl<number | null>(this.initial.resolutionY, RESOLUTION_VALIDATORS),
    resolutionPercentage: new FormControl<number | null>(this.initial.resolutionPercentage, PERCENTAGE_VALIDATORS),
    resolutionMode: new FormControl<'preset' | 'custom' | null>('preset', Validators.required),
    resolutionPreset: new FormControl<string | null>('fhd1080', Validators.required),
    outputFormat: new FormControl('PNG', Validators.required),
    jpegQuality: new FormControl(90, [Validators.required, Validators.min(1), Validators.max(100)]),
    colorDepth: new FormControl('16', Validators.required),
    frame: new FormControl<number | null>(this.initial.frame, FRAME_VALIDATORS),
    tilingConfig: new FormControl(this.data.prefill?.tilingConfig ?? '4x4', Validators.required),
    startFrame: new FormControl<number | null>(this.initial.startFrame, FRAME_VALIDATORS),
    endFrame: new FormControl<number | null>(this.initial.endFrame, FRAME_VALIDATORS),
    frameStep: new FormControl<number | null>(this.initial.frameStep, [Validators.required, Validators.min(1)]),
    animTilingConfig: new FormControl(this.data.prefill?.animTilingConfig ?? 'NONE', Validators.required),
    generateVideo: new FormControl(false),
    videoPreset: new FormControl('web_h264'),
    videoFramerate: new FormControl<VideoFramerate>(this.framerate.rate),
    videoContainer: new FormControl('mp4'),
    videoCodec: new FormControl('libx264'),
    videoCrf: new FormControl(23, [Validators.min(0), Validators.max(51)]),
  }, { validators: [frameRangeValidator] });

  constructor() {
    this.ffmpegStatus.load().subscribe();
    this.syncSamplesControl();
    this.syncFrameControls();
  }

  onRenderTypeChange(): void {
    this.syncFrameControls();
    this.resetFormatIfNeeded();
  }

  /**
   * Only the shown frame fields count: `frame` for a single job, start, end
   * and step for an animation, none for a tiled job (which renders the
   * scene's current frame). `getRawValue()` still reads the hidden ones.
   */
  private syncFrameControls(): void {
    const c = this.form.controls;
    const single = this.renderType === 'single', animation = this.renderType === 'animation';
    for (const [ctrl, on] of [[c.frame, single], [c.startFrame, animation], [c.endFrame, animation],
      [c.frameStep, animation]] as const) {
      if (on) ctrl.enable({ emitEvent: false }); else ctrl.disable({ emitEvent: false });
    }
    this.form.updateValueAndValidity({ emitEvent: false });
    // SC-FM-5, #645, #649: a prefilled frame or frame range that is wrong shows its error at once.
    for (const ctrl of [c.frame, c.startFrame, c.endFrame]) {
      if (ctrl.enabled && ctrl.invalid) ctrl.markAsTouched();
    }
    if (this.form.hasError('endFrameBeforeStart')) c.endFrame.markAsTouched();
  }

  /** The engine changed: show the scene's samples for it (SC-FM-2); Workbench has none. */
  onEngineChange(): void {
    if (this.scene) {
      this.form.controls.samples.setValue(sceneSamples(this.scene, this.form.controls.renderEngine.value));
    }
    this.syncSamplesControl();
  }

  /**
   * The samples range follows the engine; Workbench hides the field, so it
   * must not block the form. Empty means the scene's own samples; with no
   * scene values every value is sent, so it is required.
   */
  private syncSamplesControl(): void {
    const samples = this.form.controls.samples;
    const engine = this.form.controls.renderEngine.value;
    samples.setValidators(samplesValidators(engine, !this.scene));
    if (engine === 'WORKBENCH') samples.disable();
    else samples.enable();
    samples.updateValueAndValidity();
  }

  onSubmit(): void {
    if (this.form.invalid) return;
    this.submitting = true;
    const v = this.form.getRawValue();
    const scene: SceneContext = { info: this.scene, featureSetShown: this.featureSetShown };
    const h = { next: (r: { name: string }) => this.done(r.name), error: (e: { error?: Record<string, unknown> }) => this.fail(e) };
    if (this.renderType === 'single') {
      this.jobService.create(buildSingleJobPayload(v, this.data.assetId, scene)).subscribe(h);
    } else if (this.renderType === 'tiled') {
      this.tiledJobService.create(buildTiledJobPayload(v, this.data.projectId, this.data.assetId, scene)).subscribe(h);
    } else {
      this.animationService.create(buildAnimationPayload(v, this.data.projectId, this.data.assetId, scene)).subscribe(h);
    }
  }

  private done(name: string): void {
    this.submitting = false;
    this.snackBar.open(`Created "${name}"`, 'Dismiss', { duration: 3000 });
    this.dialogRef.close(name);
  }

  private fail(err: { error?: Record<string, unknown> }): void {
    this.submitting = false;
    this.snackBar.open(parseJobCreateError(err.error), 'Dismiss', { duration: 5000 });
  }
}

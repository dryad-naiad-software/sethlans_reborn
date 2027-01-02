// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { FormControl, FormGroup, Validators } from '@angular/forms';
import { Observable } from 'rxjs';
import { AnimationService, VideoFramerate } from '../../core/services/animation.service';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { JobPriority, DEFAULT_PRIORITY } from '../../core/services/priority.util';
import { CyclesFeatureSet, SceneInfo } from '../../core/services/scene-info.types';
import { blenderHasFeatureSet } from '../../core/services/blender-version.util';
import { OUTPUT_FORMATS, TILED_OUTPUT_FORMATS, HDR_FORMATS } from '../projects/render-payload.util';
import { buildSingleJobPayload, buildTiledJobPayload, buildAnimationPayload,
  SceneContext } from '../projects/job-create-payload.util';
import { sceneSamples, scenePrefill, sceneVideoFramerate, unknownEngineNote } from '../projects/scene-prefill.util';
import { FRAME_VALIDATORS, PERCENTAGE_VALIDATORS, RESOLUTION_VALIDATORS, frameRangeValidator,
  samplesValidators } from '../projects/job-create-form.validators';
import { JobPrefillData, RenderType } from '../projects/job-create-form.types';
import { refusable } from './refusable.util';

export interface RenderFormInit {
  /** The scene's own settings; `null` when there are none. */
  scene: SceneInfo | null;
  blenderSeries: string | null;
  renderType: RenderType;
  /** Values of an earlier render. */
  prefill?: JobPrefillData;
  name?: string;
}

export interface RenderApi {
  jobs: JobService;
  tiled: TiledJobService;
  animations: AnimationService;
}

/**
 * Everything a new render is made from, apart from the scene file. Guided and
 * advanced show the same instance, so what was entered in one is there in the other.
 */
export class RenderForm {
  readonly scene: SceneInfo | null;
  readonly engineNote: string | null;
  readonly framerateNote: string | null;
  blenderSeries: string | null;
  renderType: RenderType;
  /** The kind was chosen by the person, not taken from the scene. */
  kindChosen = false;
  /** Set when a change of one field had to change another one. */
  notice = '';
  /** "Other size" or other samples were chosen: their fields stay open whatever the numbers are. */
  sizeOther = false;
  samplesOther = false;
  /** The values the form opened with, to name what was changed. */
  readonly start: ReturnType<typeof scenePrefill>;
  readonly form;
  /** Marks the name as refused by the manager. */
  readonly refuseName: (message: string) => void;

  constructor(init: RenderFormInit) {
    this.scene = init.scene;
    this.blenderSeries = init.blenderSeries;
    this.renderType = init.renderType;
    this.engineNote = unknownEngineNote(this.scene);
    const framerate = sceneVideoFramerate(this.scene);
    this.framerateNote = framerate.note;
    const initial = this.start = scenePrefill(this.scene, init.prefill);
    this.form = new FormGroup({
      name: new FormControl(init.name ?? '', [Validators.required, Validators.minLength(4), Validators.maxLength(40)]),
      priority: new FormControl<JobPriority>(DEFAULT_PRIORITY, { nonNullable: true }),
      renderEngine: new FormControl<string | null>(initial.renderEngine, Validators.required),
      renderDevice: new FormControl(init.prefill?.renderDevice ?? 'ANY', Validators.required),
      // Validators per engine: syncSamples().
      samples: new FormControl<number | null>(initial.samples),
      featureSet: new FormControl<CyclesFeatureSet>(initial.featureSet),
      resolutionX: new FormControl<number | null>(initial.resolutionX, RESOLUTION_VALIDATORS),
      resolutionY: new FormControl<number | null>(initial.resolutionY, RESOLUTION_VALIDATORS),
      resolutionPercentage: new FormControl<number | null>(initial.resolutionPercentage, PERCENTAGE_VALIDATORS),
      outputFormat: new FormControl('PNG', Validators.required),
      jpegQuality: new FormControl(90, [Validators.required, Validators.min(1), Validators.max(100)]),
      colorDepth: new FormControl('16', Validators.required),
      frame: new FormControl<number | null>(initial.frame, FRAME_VALIDATORS),
      tilingConfig: new FormControl(init.prefill?.tilingConfig ?? '4x4', Validators.required),
      startFrame: new FormControl<number | null>(initial.startFrame, FRAME_VALIDATORS),
      endFrame: new FormControl<number | null>(initial.endFrame, FRAME_VALIDATORS),
      frameStep: new FormControl<number | null>(initial.frameStep, [Validators.required, Validators.min(1)]),
      animTilingConfig: new FormControl(init.prefill?.animTilingConfig ?? 'NONE', Validators.required),
      generateVideo: new FormControl(false),
      videoPreset: new FormControl('web_h264'),
      videoFramerate: new FormControl<VideoFramerate>(framerate.rate),
      videoContainer: new FormControl('mp4'),
      videoCodec: new FormControl('libx264'),
      videoCrf: new FormControl(23, [Validators.min(0), Validators.max(51)]),
    }, { validators: [frameRangeValidator] });
    this.refuseName = refusable(this.form.controls.name);
    // A video quality that is not sent must not hold the form back.
    const { generateVideo, videoCrf } = this.form.controls;
    generateVideo.valueChanges.subscribe(on => {
      if (!on && videoCrf.invalid) videoCrf.setValue(23);
    });
    this.syncSamples();
    this.syncFrames();
  }

  /** A tiled picture or a tiled animation: the form shows the final size. */
  get isTiled(): boolean {
    return this.renderType === 'tiled'
      || (this.renderType === 'animation' && this.form.controls.animTilingConfig.value !== 'NONE');
  }

  get availableFormats(): typeof OUTPUT_FORMATS {
    return this.isTiled ? TILED_OUTPUT_FORMATS : OUTPUT_FORMATS;
  }

  /** The feature set field: Cycles on a Blender below 5.0 (#244). */
  get featureSetShown(): boolean {
    return this.form.controls.renderEngine.value === 'CYCLES' && blenderHasFeatureSet(this.blenderSeries);
  }

  /** How many frames the render has; 0 while the range is not usable. */
  get frameCount(): number {
    if (this.renderType !== 'animation') return 1;
    const { startFrame, endFrame, frameStep } = this.form.getRawValue();
    if (startFrame == null || endFrame == null || !frameStep || frameStep < 1 || endFrame < startFrame) return 0;
    return Math.floor((endFrame - startFrame) / frameStep) + 1;
  }

  setRenderType(type: RenderType): void {
    this.renderType = type;
    this.kindChosen = true;
    this.onRenderTypeChange();
  }

  onRenderTypeChange(): void {
    // Without an animation there is no video field to put a wrong quality right in.
    const crf = this.form.controls.videoCrf;
    if (this.renderType !== 'animation' && crf.invalid) crf.setValue(23);
    this.syncFrames();
    this.resetFormatIfNeeded();
  }

  resetFormatIfNeeded(): void {
    const current = this.form.controls.outputFormat.value;
    this.notice = '';
    // A quality that is not sent must not hold the form back.
    const quality = this.form.controls.jpegQuality;
    if (current !== 'JPEG' && quality.invalid) quality.setValue(90);
    if (current && !this.availableFormats.some(f => f.value === current)) {
      const label = OUTPUT_FORMATS.find(f => f.value === current)?.label ?? current;
      this.form.patchValue({ outputFormat: 'PNG' });
      this.notice = `${label} cannot be used for a picture that is split into tiles. PNG is selected.`;
    }
    if (current && HDR_FORMATS.has(current)) {
      if (this.form.controls.generateVideo.value) this.notice += ' The video is switched off.';
      this.form.patchValue({ generateVideo: false });
    }
  }

  /** The engine changed: show the scene's samples for it; Workbench has none. */
  onEngineChange(): void {
    this.samplesOther = false;
    if (this.scene) {
      this.form.controls.samples.setValue(sceneSamples(this.scene, this.form.controls.renderEngine.value));
    }
    this.syncSamples();
  }

  /**
   * The samples range follows the engine; Workbench hides the field, so it
   * must not block the form. Empty means the scene's own samples; with no
   * scene values every value is sent, so it is required.
   */
  syncSamples(): void {
    const samples = this.form.controls.samples;
    const engine = this.form.controls.renderEngine.value;
    samples.setValidators(samplesValidators(engine, !this.scene));
    if (engine === 'WORKBENCH') samples.disable();
    else samples.enable();
    samples.updateValueAndValidity();
  }

  /**
   * Only the frame fields of the chosen kind count: `frame` for one picture,
   * first, last and step for an animation, none for a large picture (which
   * renders the scene's current frame). `getRawValue()` still reads the others.
   */
  syncFrames(): void {
    const c = this.form.controls;
    const single = this.renderType === 'single', animation = this.renderType === 'animation';
    for (const [ctrl, on] of [[c.frame, single], [c.startFrame, animation], [c.endFrame, animation],
      [c.frameStep, animation]] as const) {
      if (on) ctrl.enable({ emitEvent: false }); else ctrl.disable({ emitEvent: false });
    }
    this.form.updateValueAndValidity({ emitEvent: false });
    // #645, #649: a prefilled frame or frame range that is wrong shows its error at once.
    for (const ctrl of [c.frame, c.startFrame, c.endFrame]) {
      if (ctrl.enabled && ctrl.invalid) ctrl.markAsTouched();
    }
    if (this.form.hasError('endFrameBeforeStart')) c.endFrame.markAsTouched();
  }

  create(api: RenderApi, projectId: string, assetId: number): Observable<{ name: string }> {
    const v = this.form.getRawValue();
    const values = { ...v, name: v.name! };
    const scene: SceneContext = { info: this.scene, featureSetShown: this.featureSetShown };
    if (this.renderType === 'single') return api.jobs.create(buildSingleJobPayload(values, assetId, scene));
    if (this.renderType === 'tiled') return api.tiled.create(buildTiledJobPayload(values, projectId, assetId, scene));
    return api.animations.create(buildAnimationPayload(values, projectId, assetId, scene));
  }
}

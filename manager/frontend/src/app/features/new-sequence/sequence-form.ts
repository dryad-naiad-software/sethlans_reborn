// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { FormControl, FormGroup, Validators } from '@angular/forms';
import { merge } from 'rxjs';
import { DEFAULT_PRIORITY, JobPriority } from '../../core/services/priority.util';
import { CreateSubmissionRequest, DiscoveryKey, PresetFacts, SequenceDiscovery } from '../../core/services/sequence.types';
import { SequenceFormValues, buildSubmissionPayload } from '../projects/sequence-submit-payload.util';
import { submissionProblems } from '../projects/sequence-submit-validation.util';
import { refusable } from '../new-render/refusable.util';

export interface SequenceStart extends Partial<DiscoveryKey> {
  sound?: boolean;
}

const SIZE = [Validators.min(64), Validators.max(16384)];

/** Everything a sequence render is made from (FR-SU-2), with the shots that were read. */
export class SequenceForm {
  readonly form;
  /** Marks a path as refused by the manager. */
  readonly refuse: Record<'map' | 'sequence' | 'preset', (message: string) => void>;
  discovery: SequenceDiscovery | null = null;
  shots: string[] = [];
  /** The ticks of a finished reading that is being made again. */
  private earlier: { key: string; shots: string[] } | null = null;

  constructor(start: SequenceStart) {
    this.form = new FormGroup({
      asset: new FormControl(start.asset ?? 0, { nonNullable: true, validators: Validators.required }),
      map: new FormControl(start.map ?? '', { nonNullable: true, validators: Validators.required }),
      sequence: new FormControl(start.sequence ?? '', { nonNullable: true, validators: Validators.required }),
      preset: new FormControl(start.preset ?? '', { nonNullable: true, validators: Validators.required }),
      // '': nothing is chosen for the user, who has to say which frames.
      selection: new FormControl<SequenceFormValues['selection'] | ''>('all', { nonNullable: true }),
      frameStart: new FormControl<number | null>(null, Validators.min(0)),
      frameEnd: new FormControl<number | null>(null, Validators.min(0)),
      resolutionX: new FormControl<number | null>(null, SIZE),
      resolutionY: new FormControl<number | null>(null, SIZE),
      frameFormat: new FormControl<'PNG' | 'EXR'>('PNG', { nonNullable: true }),
      videoPreset: new FormControl('', { nonNullable: true }),
      sound: new FormControl(start.sound ?? false, { nonNullable: true }),
      mergeSound: new FormControl(false, { nonNullable: true }),
      draft: new FormControl(false, { nonNullable: true }),
      priority: new FormControl<JobPriority>(DEFAULT_PRIORITY, { nonNullable: true }),
      temporalSamples: new FormControl<number | null>(null, Validators.min(1)),
      spatialSamples: new FormControl<number | null>(null, Validators.min(1)),
      screenPercentage: new FormControl<number | null>(null, [Validators.min(10), Validators.max(100)]),
      motionBlurOff: new FormControl(false, { nonNullable: true }),
      heavyEffectsOff: new FormControl(false, { nonNullable: true }),
    });
    const c = this.form.controls;
    this.refuse = { map: refusable(c.map), sequence: refusable(c.sequence), preset: refusable(c.preset) };
    this.syncDisabled();
    this.form.valueChanges.subscribe(() => this.syncDisabled());
    merge(c.asset.valueChanges, c.map.valueChanges, c.sequence.valueChanges, c.preset.valueChanges).subscribe(() => {
      if (c.selection.value === 'shots') c.selection.setValue('all');
    });
  }

  values(): SequenceFormValues { return this.form.getRawValue() as SequenceFormValues; }

  key(): DiscoveryKey | null {
    const v = this.values();
    if (!v.asset || !v.map.trim() || !v.sequence.trim() || !v.preset.trim()) return null;
    return { asset: v.asset, map: v.map.trim(), sequence: v.sequence.trim(), preset: v.preset.trim() };
  }

  /** The ticks of the last finished reading of these values; `null` when a newer one has finished, or none. */
  get ticksBefore(): string[] | null {
    const key = this.key();
    return key && this.earlier?.key === JSON.stringify(key) ? this.earlier.shots : null;
  }

  setDiscovery(discovery: SequenceDiscovery | null): void {
    const old = this.discovery;
    if (discovery?.status === 'DONE') this.earlier = null;
    else if (old?.status === 'DONE') {
      // Told before the ticks are cleared: keep them for the next reading of the same values.
      const { asset, map, sequence, preset } = old;
      this.earlier = { key: JSON.stringify({ asset, map, sequence, preset }), shots: this.shots };
    }
    this.discovery = discovery;
    if (this.facts()?.can_exr === false && this.form.controls.frameFormat.value === 'EXR') {
      this.form.controls.frameFormat.setValue('PNG');
    }
    this.syncDisabled();
  }

  /** What the preset can do, once the shots are read; its keys may be missing. */
  facts(): Partial<PresetFacts> | null {
    return this.discovery?.status === 'DONE' ? this.discovery.preset_facts : null;
  }

  presetSize(): string | null {
    const size = this.facts()?.resolution;
    return size ? `${size[0]} x ${size[1]}` : null;
  }

  canMerge(): boolean {
    const v = this.values();
    return v.sound && this.facts()?.can_sound !== false && v.frameFormat === 'PNG' && v.videoPreset !== '';
  }

  /** What the API would refuse, as plain messages (blocks the start). */
  problems(): string[] { return submissionProblems(this.values(), this.discovery); }

  canSubmit(): boolean {
    const v = this.values();
    if (this.form.invalid || this.key() === null || this.problems().length > 0) return false;
    if ((v.resolutionX === null) !== (v.resolutionY === null)) return false;
    if ((v.selection as string) === '') return false;
    if (v.selection === 'shots') return this.shots.length > 0;
    if (v.selection === 'range') return v.frameStart !== null && v.frameEnd !== null && v.frameStart <= v.frameEnd;
    return true;
  }

  payload(): CreateSubmissionRequest {
    const values = this.values();
    values.sound = values.sound && this.facts()?.can_sound !== false;
    values.mergeSound = values.mergeSound && this.canMerge();
    return buildSubmissionPayload(values, this.shots);
  }

  /** Reactive controls are disabled in code; a template [disabled] would not apply to them. */
  private syncDisabled(): void {
    const c = this.form.controls;
    const set = (control: FormControl, off: boolean): void => {
      if (off && control.enabled) control.disable({ emitEvent: false });
      else if (!off && !control.enabled) control.enable({ emitEvent: false });
    };
    set(c.videoPreset, c.frameFormat.value === 'EXR');
    set(c.sound, this.facts()?.can_sound === false);
    set(c.mergeSound, !this.canMerge());
  }
}

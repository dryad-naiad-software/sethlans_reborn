// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { dayAndTime } from '../../shared/time-text.util';
import { parseRenderSettings } from '../projects/render-payload.util';
import { machineText } from './part-text.util';
import { Fact } from './render-text.util';
import { BlenderRecord } from './top-render.data';

const ENGINES: Record<string, string> = { CYCLES: 'Cycles', BLENDER_EEVEE_NEXT: 'Eevee', BLENDER_EEVEE: 'Eevee', WORKBENCH: 'Workbench' };
const DEVICES: Record<string, string> = { ANY: 'any', GPU: 'graphics card', CPU: 'processor' };

function tilesText(record: BlenderRecord): string {
  if ('tile_count_x' in record) return `${record.tile_count_x} x ${record.tile_count_y}`;
  return 'tiling_config' in record && record.tiling_config !== 'NONE' ? `${record.tiling_config.replace('x', ' x ')} for each frame` : '';
}

function framesText(record: BlenderRecord): string {
  if (!('start_frame' in record)) return '';
  if (record.end_frame <= record.start_frame) return String(record.start_frame);
  const step = 'frame_step' in record && record.frame_step > 1 ? `, every ${record.frame_step}` : '';
  return `${record.start_frame} to ${record.end_frame}${step}`;
}

const NO_CARD = { not_known: 'card not known', not_recorded: 'card not recorded' };
/** The engines whose card the graphics driver chooses. */
const ANY_CARD = ['BLENDER_EEVEE_NEXT', 'BLENDER_EEVEE', 'WORKBENCH'];

/** Only a single image is one job, with one machine. */
function machineOf(record: BlenderRecord): string {
  if (!('assigned_worker' in record)) return '';
  const name = record.assigned_worker_name || record.assigned_worker_hostname;
  return machineText(name, record.rendered_on ?? (name && record.rendered_on_unknown ? NO_CARD[record.rendered_on_unknown] : null));
}

/** Why the card is not known; the machine may also never have named it, whatever the engine. */
export function cardNote(record: BlenderRecord): string {
  const anyCard = 'assigned_worker' in record && record.rendered_on_unknown === 'not_known' && ANY_CARD.includes(record.render_engine);
  return anyCard ? 'Eevee and Workbench may use any card of the machine.' : '';
}

/** What a render was made with; a line with nothing to say is left out. */
export function settingsOf(record: BlenderRecord, now = new Date()): Fact[] {
  const { samples, resolutionPercentage } = parseRenderSettings(record.render_settings);
  const facts: Fact[] = [
    { label: 'Engine', value: ENGINES[record.render_engine] ?? record.render_engine },
    { label: 'Device', value: DEVICES[record.render_device] ?? record.render_device },
    { label: 'Samples', value: samples === undefined ? 'as in the scene' : String(samples) },
    { label: 'Scale', value: resolutionPercentage === undefined ? '' : `${resolutionPercentage}%` },
    { label: 'Frames', value: framesText(record) },
    { label: 'Tiles', value: tilesText(record) },
    { label: 'Blender', value: record.effective_blender_version?.resolved_version ?? '' },
    { label: 'Created', value: dayAndTime(record.submitted_at, now) },
    { label: 'Machine', value: machineOf(record) },
  ];
  return facts.filter(fact => fact.value);
}

@Component({
  selector: 'app-render-settings',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <dl>@for (fact of facts(); track fact.label) { <div><dt>{{ fact.label }}</dt><dd>{{ fact.value }}</dd></div> }</dl>
    @if (note()) { <p class="card-note">{{ note() }}</p> }
  `,
  styles: [`
    dl { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 190px), 1fr)); gap: 12px 24px; margin: 0; }
    dt { color: var(--dim); font-size: 13px; }
    dd { margin: 0; overflow-wrap: anywhere; }
    .card-note { margin: 12px 0 0; color: var(--dim); font-size: 13px; }
  `],
})
export class RenderSettingsComponent {
  readonly record = input.required<BlenderRecord>();
  protected readonly facts = computed(() => settingsOf(this.record()));
  protected readonly note = computed(() => cardNote(this.record()));
}

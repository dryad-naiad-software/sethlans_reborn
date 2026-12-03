// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, input, output, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatRadioModule } from '@angular/material/radio';
import { MatIconModule } from '@angular/material/icon';
import { Asset } from '../../core/services/asset.service';
import { SceneSummaryComponent } from './scene-summary.component';

/** The first error text of a refused upload or scene call (a field error, else `detail`). */
export function sceneCallErrorText(err: { error?: Record<string, unknown> } | null, fallback: string): string {
  const body = err?.error ?? {};
  for (const key of ['blend_file', 'blend_path', 'scene_status', 'non_field_errors']) {
    const value = body[key];
    if (Array.isArray(value) && typeof value[0] === 'string') return value[0];
  }
  return typeof body['detail'] === 'string' ? body['detail'] : fallback;
}

/** Shown instead of the buttons to a user who is not an admin (the scene calls are admin-only). */
export const ADMIN_ONLY_NOTE = 'Only an admin can choose the .blend or read the scene again.';

/**
 * Where the scene read of a new asset stands (Blender scenes SC-FM-1):
 * `choose` lists the .blend files of the zip and asks for one, `failed`
 * gives the reason and "Read again", `ready` shows the summary. The parent
 * makes the calls; this panel only emits what the user picked.
 */
@Component({
  selector: 'app-scene-read-panel',
  standalone: true,
  imports: [MatButtonModule, MatRadioModule, MatIconModule, SceneSummaryComponent],
  template: `
    @switch (asset().scene_status) {
      @case ('choose') {
        <p>The zip holds more than one .blend. Choose the scene to render:</p>
        <mat-radio-group class="candidates" aria-label="The .blend to render"
                         [value]="chosen()" (change)="chosen.set($event.value)">
          @for (c of asset().blend_candidates; track c) {
            <mat-radio-button [value]="c">{{ c }}</mat-radio-button>
          }
        </mat-radio-group>
        @if (canAct()) {
          <button mat-flat-button color="primary" class="use-blend" [disabled]="!chosen() || busy()"
                  (click)="chooseBlend.emit(chosen()!)">
            Use this .blend
          </button>
        } @else { <p class="admin-note">{{ adminOnlyNote }}</p> }
      }
      @case ('failed') {
        <p class="scene-error" role="alert"><mat-icon>error</mat-icon> {{ asset().scene_error }}</p>
        @if (canAct()) {
          <button mat-stroked-button class="read-again" [disabled]="busy()" (click)="readAgain.emit()">
            Read again
          </button>
        } @else { <p class="admin-note">{{ adminOnlyNote }}</p> }
      }
      @case ('ready') {
        @if (asset().scene_info; as info) {
          <app-scene-summary [info]="info" [blenderSeries]="blenderSeries()" />
        }
      }
    }
  `,
  styles: [`
    .candidates { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; overflow-wrap: anywhere; }
    .scene-error { display: flex; gap: 6px; align-items: flex-start; color: #b00020; }
    .admin-note { font-size: 13px; margin: 0; }
  `],
})
export class SceneReadPanelComponent {
  readonly asset = input.required<Asset>();
  /** The project's Blender series, for the version error. */
  readonly blenderSeries = input<string | null>(null);
  /** A choose-blend or read-scene call is running. */
  readonly busy = input(false);
  /** The user may make the calls (choose-blend and read-scene are admin-only). */
  readonly canAct = input(true);
  readonly adminOnlyNote = ADMIN_ONLY_NOTE;

  readonly chooseBlend = output<string>();
  readonly readAgain = output<void>();

  readonly chosen = signal<string | null>(null);
}

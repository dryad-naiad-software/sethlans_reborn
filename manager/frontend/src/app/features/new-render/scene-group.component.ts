// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, ElementRef, inject, output, viewChild } from '@angular/core';
import { ReactiveFormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { SceneReadPanelComponent } from '../projects/scene-read-panel.component';
import { sceneVersionError } from '../projects/scene-prefill.util';
import { SceneFactsComponent } from './scene-facts.component';
import { NewRenderStore } from './new-render.store';
import { SceneUpload } from './scene-upload.service';

/** U1: how to pack a scene so the workers find every file. */
export const PACKING_RULES =
  'Upload a .blend with its files packed (File > External Data > Pack Resources). Linked libraries, movies, ' +
  'image and VDB sequences, Alembic and USD caches and simulation caches on disk go in a .zip with the .blend ' +
  'instead, in its folder or below it, with relative paths (File > External Data > Make Paths Relative). ' +
  'Letter case in file names must match.';

/** The scene: the file to choose and send, and afterwards what the manager read from it. */
@Component({
  selector: 'app-scene-group',
  standalone: true,
  imports: [
    ReactiveFormsModule, RouterLink, MatButtonModule, MatFormFieldModule, MatInputModule, MatSelectModule,
    MatProgressBarModule, SceneReadPanelComponent, SceneFactsComponent,
  ],
  templateUrl: './scene-group.component.html',
  styles: [`
    .drop { padding: 22px; margin-bottom: 14px; border: 2px dashed var(--edge); border-radius: 8px; text-align: center; }
    .drop.over { border-color: var(--run); }
    .send-scene { display: block; margin: 6px 0 12px; }
    .file-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 16px; }
    .file-name { flex: 1 1 200px; margin: 0; font-weight: 600; }
    .file-name span { display: block; color: var(--dim); font-size: 13px; font-weight: 400; }
    .fine { color: var(--go); font-weight: 600; }
    .lacking { color: var(--hold); font-weight: 600; }
  `],
})
export class SceneGroupComponent {
  protected readonly store = inject(NewRenderStore);
  protected readonly uploads = inject(SceneUpload);
  readonly packingRules = PACKING_RULES;
  readonly uploadAsked = output<void>();
  readonly removeAsked = output<void>();
  private readonly picker = viewChild<ElementRef<HTMLInputElement>>('picker');
  protected over = false;

  protected browse(): void { this.picker()?.nativeElement.click(); }

  protected picked(event: Event): void {
    const field = event.target as HTMLInputElement;
    if (field.files?.length) this.uploads.chooseFile(field.files[0]);
    field.value = '';
  }

  protected drag(event: DragEvent, over: boolean): void {
    event.preventDefault();
    this.over = over;
  }

  protected drop(event: DragEvent): void {
    this.drag(event, false);
    const file = event.dataTransfer?.files[0];
    if (file && !this.uploads.uploading()) this.uploads.chooseFile(file);
  }

  protected facts(): string {
    const asset = this.store.asset()!;
    const made = asset.scene_info?.saved_with;
    const size = asset.scene_size;
    const text = size === null ? '' : size >= 1024 ** 2 ? `${Math.round(size / 1024 ** 2)} MB` : `${Math.ceil(size / 1024)} KB`;
    return [made && `made with Blender ${made}`, text].filter(Boolean).join(', ');
  }

  /** Something about the scene to read, besides missing files. */
  protected warned(): boolean {
    const info = this.store.asset()?.scene_info;
    const series = this.store.project()?.blender_version_details?.series;
    return !!info && !!(info.warnings.length || info.outside_files.length || info.outside_unchecked
      || sceneVersionError(info, series));
  }

  protected missingCount(): number {
    const info = this.store.asset()?.scene_info;
    return info ? info.missing_files.length + info.missing_more : 0;
  }
}

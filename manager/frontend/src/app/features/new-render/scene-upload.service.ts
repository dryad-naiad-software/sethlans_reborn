// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpEventType } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Subscription } from 'rxjs';
import { AssetService } from '../../core/services/asset.service';
import { Project, ProjectService } from '../../core/services/project.service';
import { sceneCallErrorText } from '../projects/scene-read-panel.component';
import { NewRenderStore } from './new-render.store';
import { nameFromFile } from './scene-values.util';

const SCENE_EXTENSIONS = ['.blend', '.zip'];

/** The chosen file on its way to the manager; a new project is made with it. */
@Injectable()
export class SceneUpload {
  private readonly store = inject(NewRenderStore);
  private readonly projects = inject(ProjectService);
  private readonly assets = inject(AssetService);
  private readonly snackBar = inject(MatSnackBar);

  readonly file = signal<File | null>(null);
  /** Percent of the upload that is sent; `null` while nothing is uploaded. */
  readonly progress = signal<number | null>(null);
  readonly uploading = computed(() => this.progress() !== null);
  private sending?: Subscription;
  private abandoned = false;
  /** The project made here; only that one goes with a failed or stopped upload. */
  private made = '';

  reset(): void {
    this.file.set(null);
    this.made = '';
  }

  chooseFile(file: File): void {
    const store = this.store;
    if (!SCENE_EXTENSIONS.some(ext => file.name.toLowerCase().endsWith(ext))) {
      store.error.set('Only .blend or .zip files are accepted');
      return;
    }
    store.error.set('');
    this.file.set(file);
    const name = store.sceneForm.controls.name;
    if (!store.project() && !name.dirty) name.setValue(nameFromFile(file.name));
    name.markAsTouched();
  }

  /** Asks whether the file may come, creates the project when there is none yet, then sends the file; `changed` names the project made or dropped. */
  start(changed: (projectId: string | null) => void): void {
    const store = this.store;
    const file = this.file();
    if (!file || this.uploading() || (!store.project() && store.sceneForm.invalid)) return;
    this.abandoned = false;
    store.error.set('');
    this.progress.set(0);
    this.sending = this.assets.checkUpload(file.size).subscribe({
      next: () => this.allowed(file, changed),
      error: err => {
        this.progress.set(null);
        store.error.set(this.reason(err));
      },
    });
  }

  private allowed(file: File, changed: (projectId: string | null) => void): void {
    const store = this.store;
    const existing = store.project();
    if (existing) {
      this.send(existing, file, changed);
      return;
    }
    const { name, version } = store.sceneForm.getRawValue();
    this.projects.create({ name, blender_version: version! }).subscribe({
      next: project => {
        if (this.abandoned) {
          this.delete(project);
          return;
        }
        this.made = project.id;
        store.setProject(project);
        changed(project.id);
        this.send(project, file, changed);
      },
      error: err => {
        this.progress.set(null);
        const taken = err.error?.name?.[0];
        if (taken) store.refuseName(taken);
        else store.error.set(err.error?.detail || 'Failed to create project');
      },
    });
  }

  /** Stops an upload that runs; a project this page made for it goes with it. */
  abandon(): void {
    if (!this.uploading()) return;
    this.abandoned = true;
    this.sending?.unsubscribe();
    this.progress.set(null);
    const project = this.store.project();
    if (project && project.id === this.made) {
      this.delete(project);
      this.store.project.set(null);
    }
  }

  private delete(project: Project): void {
    this.projects.delete(project.id).subscribe({ error: () => undefined });
  }

  /** Without an answer (`status` 0) the connection broke off; the next try asks the manager first again. */
  private reason(err: { status?: number; error?: Record<string, unknown> }): string {
    return sceneCallErrorText(err, err.status === 0
      ? 'The connection to the manager broke off. Try again.' : 'Asset upload failed');
  }

  private send(project: Project, file: File, changed: (projectId: string | null) => void): void {
    this.sending = this.assets.upload(project.id, file.name, file).subscribe({
      next: event => {
        if (event.type === HttpEventType.UploadProgress && event.total) {
          this.progress.set(Math.round((100 * event.loaded) / event.total));
        }
        if (event.type === HttpEventType.Response) {
          this.progress.set(null);
          this.store.setAsset(event.body);
          if (!event.body) this.store.error.set('The manager did not answer with the scene. Load the page again.');
        }
      },
      error: err => {
        this.progress.set(null);
        const reason = this.reason(err);
        this.store.error.set(reason);
        if (project.id !== this.made) return;
        this.delete(project);
        this.store.project.set(null);
        changed(null);
        this.snackBar.open(reason, 'Dismiss', { duration: 5000 });
      },
    });
  }
}

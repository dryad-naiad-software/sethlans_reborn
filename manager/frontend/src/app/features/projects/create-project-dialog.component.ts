// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject, OnInit } from '@angular/core';
import { ReactiveFormsModule, FormGroup, FormControl, Validators } from '@angular/forms';
import { MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { HttpEventType } from '@angular/common/http';
import { Observable } from 'rxjs';
import { ProjectService, Project } from '../../core/services/project.service';
import { AssetService, Asset } from '../../core/services/asset.service';
import {
  SupportedVersionService,
  SupportedVersion,
} from '../../core/services/supported-version.service';
import { SceneReadPanelComponent, sceneCallErrorText } from './scene-read-panel.component';

/** U1: how to pack a scene so the workers find every file. */
export const PACKING_RULES =
  'Upload a .blend with its files packed (File > External Data > Pack Resources; linked libraries also need ' +
  'Pack Linked Libraries, with their own files packed inside them first). Movies, image and VDB sequences, ' +
  'Alembic and USD caches and simulation caches on disk cannot be packed: upload a .zip with the .blend and ' +
  'those files in its folder or below it, with relative paths (File > External Data > Make Paths Relative). ' +
  'Letter case in file names must match.';

const SCENE_EXTENSIONS = ['.blend', '.zip'];

@Component({
  selector: 'app-create-project-dialog',
  standalone: true,
  imports: [
    ReactiveFormsModule, MatDialogModule, MatFormFieldModule,
    MatInputModule, MatSelectModule, MatButtonModule, MatIconModule,
    MatProgressBarModule, MatSnackBarModule, SceneReadPanelComponent,
  ],
  templateUrl: './create-project-dialog.component.html',
  styles: [`
    .form-fields { display: flex; flex-direction: column; gap: 16px; min-width: 400px; }
    .full-width { width: 100%; }
    .file-row { display: flex; align-items: center; }
    .packing-rules { font-size: 13px; margin: 0; }
    .progress-section { margin-top: 8px; }
    .progress-label { text-align: right; font-size: 12px; color: rgba(0,0,0,0.6); }
  `],
})
export class CreateProjectDialogComponent implements OnInit {
  private readonly dialogRef = inject(MatDialogRef<CreateProjectDialogComponent>);
  private readonly projectService = inject(ProjectService);
  private readonly assetService = inject(AssetService);
  private readonly versionService = inject(SupportedVersionService);
  private readonly snackBar = inject(MatSnackBar);

  readonly packingRules = PACKING_RULES;
  versions: SupportedVersion[] = [];
  selectedFile: File | null = null;
  uploading = false;
  uploadProgress = 0;
  /** The created project and its uploaded asset; the dialog then shows the scene read. */
  project: Project | null = null;
  asset: Asset | null = null;
  /** A choose-blend or read-scene call is running. */
  busy = false;

  form = new FormGroup({
    name: new FormControl('', [
      Validators.required,
      Validators.minLength(4),
      Validators.maxLength(40),
    ]),
    blenderVersion: new FormControl<number | null>(null, Validators.required),
  });

  ngOnInit(): void {
    this.versionService.list().subscribe({
      next: (versions) => {
        this.versions = versions;
        const defaultV = versions.find(v => v.is_default);
        if (defaultV) this.form.controls.blenderVersion.setValue(defaultV.id);
      },
      error: () => {
        this.snackBar.open('Failed to load Blender versions', 'Dismiss', { duration: 5000 });
      },
    });
  }

  onFileSelected(event: Event): void {
    const input = event.target as HTMLInputElement;
    if (!input.files?.length) return;
    const file = input.files[0];
    if (!SCENE_EXTENSIONS.some(ext => file.name.toLowerCase().endsWith(ext))) {
      this.snackBar.open('Only .blend or .zip files are accepted', 'Dismiss', { duration: 5000 });
      return;
    }
    this.selectedFile = file;
  }

  onSubmit(): void {
    if (this.form.invalid || !this.selectedFile) return;
    this.uploading = true;
    this.uploadProgress = 0;

    const name = this.form.controls.name.value!;
    const blenderVersion = this.form.controls.blenderVersion.value!;

    this.projectService.create({ name, blender_version: blenderVersion }).subscribe({
      next: (project) => this.uploadAsset(project),
      error: (err) => {
        this.uploading = false;
        const msg = err.error?.name?.[0] || err.error?.detail || 'Failed to create project';
        this.snackBar.open(msg, 'Dismiss', { duration: 5000 });
      },
    });
  }

  /** SC-FM-1: choose the .blend of a zip; the manager reads it before it answers. */
  chooseBlend(blendPath: string): void {
    if (this.asset) this.sceneCall(this.assetService.chooseBlend(this.asset.id, blendPath));
  }

  /** SC-FM-1: read a failed scene again. */
  readAgain(): void {
    if (this.asset) this.sceneCall(this.assetService.readScene(this.asset.id));
  }

  done(): void {
    this.dialogRef.close(this.project);
  }

  private sceneCall(call: Observable<Asset>): void {
    this.busy = true;
    call.subscribe({
      next: (asset) => { this.asset = asset; this.busy = false; },
      error: (err) => {
        this.busy = false;
        this.snackBar.open(sceneCallErrorText(err, 'Reading the scene failed'), 'Dismiss', { duration: 5000 });
        this.refreshAsset();
      },
    });
  }

  /** After a refused call: fetch the asset again, so the dialog shows its current state. */
  private refreshAsset(): void {
    const current = this.asset;
    if (!current || !this.project) return;
    this.assetService.list({ project: this.project.id }).subscribe({
      next: (assets) => { this.asset = assets.find(a => a.id === current.id) ?? current; },
      error: () => { /* keep what is shown; the snackbar already reported the refusal */ },
    });
  }

  private uploadAsset(project: Project): void {
    this.assetService
      .upload(project.id, this.selectedFile!.name, this.selectedFile!)
      .subscribe({
        next: (event) => {
          if (event.type === HttpEventType.UploadProgress && event.total) {
            this.uploadProgress = Math.round((100 * event.loaded) / event.total);
          }
          if (event.type === HttpEventType.Response) {
            this.uploading = false;
            this.project = project;
            this.asset = event.body;
            // No body to show the scene read from: nothing more to do here.
            if (!event.body) this.done();
          }
        },
        error: (err) => {
          this.uploading = false;
          this.projectService.delete(project.id).subscribe();
          this.snackBar.open(sceneCallErrorText(err, 'Asset upload failed'), 'Dismiss', { duration: 5000 });
        },
      });
  }
}

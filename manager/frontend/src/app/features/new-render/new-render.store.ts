// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject, signal } from '@angular/core';
import { FormControl, FormGroup, Validators } from '@angular/forms';
import { Observable, Subject, catchError, forkJoin, map, of, switchMap } from 'rxjs';
import { Asset, AssetService } from '../../core/services/asset.service';
import { AuthService } from '../../core/services/auth.service';
import { Project, ProjectService } from '../../core/services/project.service';
import { SupportedVersion, SupportedVersionService } from '../../core/services/supported-version.service';
import { JobPrefillData } from '../projects/job-create-form.types';
import { sceneCallErrorText } from '../projects/scene-read-panel.component';
import { RenderForm } from './render-form';
import { refusable } from './refusable.util';
import { ProjectRender, ProjectRendersService, MAX_RENDERS } from '../../core/services/project-renders.service';
import { freeName } from './scene-values.util';
import { applyDraft, dropDraft, readDraft } from './render-draft.util';
import { keepEntered } from './entered-values.util';
import { EarlierRender } from './earlier-render.service';
import { matchingVersion, versionSentence } from './scene-values.util';

const NAME_RULES = [Validators.required, Validators.minLength(4), Validators.maxLength(40)];

/** The project and its scene behind a new render; the render's own values are in `model`. */
@Injectable()
export class NewRenderStore {
  private readonly projects = inject(ProjectService);
  private readonly assets = inject(AssetService);
  private readonly versionService = inject(SupportedVersionService);
  private readonly earlier = inject(EarlierRender);
  private readonly renders = inject(ProjectRendersService);
  private readonly auth = inject(AuthService);
  /** The project's renders: a new one does not start with a name that is taken. */
  private taken: ProjectRender[] = [];

  readonly sceneForm = new FormGroup({
    name: new FormControl('', { nonNullable: true, validators: NAME_RULES }),
    version: new FormControl<number | null>(null, Validators.required),
  });
  /** Marks the project name as refused by the manager. */
  readonly refuseName = refusable(this.sceneForm.controls.name);
  readonly versions = signal<SupportedVersion[]>([]);
  readonly project = signal<Project | null>(null);
  readonly asset = signal<Asset | null>(null);
  /** All of the project's assets, newest first (an Unreal render may choose one). */
  readonly assetList = signal<Asset[]>([]);
  readonly busy = signal(false);
  readonly error = signal('');
  readonly model = signal<RenderForm | null>(null);
  readonly loading = signal(true);
  /** The project and its scene were read, or the upload made the scene. */
  readonly ready = new Subject<void>();
  readonly missing = signal(false);
  /** This page makes the project; otherwise it was there before. */
  newProject = true;
  /** The project was there before, without a scene. */
  addsScene = false;
  from = '';
  private prefill?: JobPrefillData;
  private saved = { name: '', version: null as number | null };

  get sentence(): string {
    return versionSentence(this.asset()?.scene_info ?? null, this.project(), this.versions());
  }

  /** Back to an empty page, for another project in the same view. */
  reset(): void {
    this.sceneForm.reset();
    this.project.set(null);
    this.asset.set(null);
    this.assetList.set([]);
    this.model.set(null);
    this.prefill = undefined;
    this.taken = [];
    this.error.set('');
    this.missing.set(false);
  }

  /** Reads what the page needs: the versions, and the project with its scene when there is one. */
  load(projectId: string | null, newProject: boolean, from: string): void {
    this.newProject = newProject;
    this.addsScene = false;
    this.from = from;
    this.loading.set(true);
    this.versionService.list().pipe(
      switchMap(versions => {
        this.versions.set(versions);
        if (!projectId) return of(null);
        return forkJoin({
          project: this.projects.get(projectId), assets: this.assets.list({ project: projectId }),
          prefill: this.earlier.prefill(from),
          renders: this.renders.list(projectId, MAX_RENDERS).pipe(
            map(answer => answer.results), catchError(() => of(null))),
        });
      }),
    ).subscribe({
      next: found => {
        this.loading.set(false);
        if (!found) {
          this.sceneForm.controls.version.setValue(this.versions().find(v => v.is_default)?.id ?? null);
          return;
        }
        this.prefill = found.prefill;
        this.taken = found.renders ?? [];
        // A project with renders is not being made any more; neither is one whose renders are unknown.
        this.newProject = newProject && found.renders?.length === 0;
        this.addsScene = this.newProject && !found.assets.length;
        this.setProject(found.project);
        this.assetList.set(found.assets);
        this.setAsset(found.assets[0] ?? null, false);
        this.ready.next();
      },
      error: err => {
        this.loading.set(false);
        this.missing.set(err.status === 404);
        this.error.set(err.status === 404 ? '' : 'The page could not be read. Load it again.');
      },
    });
  }

  chooseBlend(blendPath: string): void {
    const asset = this.asset();
    if (asset) this.sceneCall(this.assets.chooseBlend(asset.id, blendPath));
  }

  readAgain(): void {
    const asset = this.asset();
    if (asset) this.sceneCall(this.assets.readScene(asset.id));
  }

  /** Saves a changed project name or Blender version of the project this page made. */
  saveProject(): void {
    const project = this.project();
    const { name, version } = this.sceneForm.getRawValue();
    if (!project || !this.newProject) return;
    const change: { name?: string; blender_version?: number } = {};
    if (name !== this.saved.name && this.sceneForm.controls.name.valid) change.name = name;
    if (version !== null && version !== this.saved.version) change.blender_version = version;
    if (!Object.keys(change).length) return;
    const before = this.saved;
    this.saved = { name: change.name ?? before.name, version: change.blender_version ?? before.version };
    this.projects.update(project.id, change).subscribe({
      next: answer => {
        this.project.set(answer);
        const model = this.model();
        if (!model) return;
        model.blenderSeries = answer.blender_version_details?.series ?? null;
        if (change.name && !model.form.controls.name.dirty) model.form.controls.name.setValue(change.name);
      },
      error: err => {
        this.saved = before;
        const taken = err.error?.name?.[0];
        if (taken) this.refuseName(taken);
        else this.error.set(err.error?.detail || 'The project could not be changed');
      },
    });
  }

  /** Removes the project this page made, unless it has renders by now; `false` then. */
  remove(): Observable<boolean> {
    const project = this.project()!;
    return this.renders.list(project.id, 1).pipe(switchMap(answer => {
      if (answer.results.length) {
        this.newProject = false;
        this.error.set('The project has renders by now, so it was not removed.');
        return of(false);
      }
      return this.projects.delete(project.id).pipe(map(() => {
        this.project.set(null);
        return true;
      }));
    }));
  }

  setProject(project: Project): void {
    this.project.set(project);
    this.saved = { name: project.name, version: project.blender_version };
    this.sceneForm.setValue({ name: project.name, version: project.blender_version }, { emitEvent: false });
  }

  /** The render's form opens once the scene's read has ended, with the scene's values when it went well. */
  setAsset(asset: Asset | null, justRead = true): void {
    this.asset.set(asset);
    if (!asset || asset.scene_status === 'choose' || this.project()?.renderer === 'UNREAL') return;
    const scene = asset.scene_status === 'ready' ? asset.scene_info : null;
    const old = this.model();
    if (old && old.scene === scene) return;
    const project = this.project()!;
    const animated = !!scene && scene.frame_end !== null && scene.frame_start !== null && scene.frame_end > scene.frame_start;
    const model = new RenderForm({
      scene, blenderSeries: project.blender_version_details?.series ?? null, prefill: this.prefill,
      renderType: this.prefill?.renderType ?? (animated ? 'animation' : 'single'),
      name: old?.form.controls.name.value ?? this.startName(project.name),
    });
    if (!old) {
      applyDraft(model, readDraft(project.id, this.auth.user?.username), asset.id, this.from);
      dropDraft(project.id); // one reload, one restore
    } else {
      keepEntered(model, old);
    }
    this.model.set(model);
    const match = justRead && this.newProject ? matchingVersion(scene, project, this.versions()) : null;
    if (match !== null && !this.sceneForm.controls.version.dirty) {
      this.sceneForm.controls.version.setValue(match);
      this.saveProject();
    }
  }

  /** A free name: the earlier render's when the form starts from one, else the project's. */
  private startName(projectName: string): string {
    const earlier = this.taken.find(render => `${render.kind}-${render.id}` === this.from);
    return freeName(earlier?.name ?? projectName, this.taken.map(render => render.name));
  }

  private sceneCall(call: Observable<Asset>): void {
    this.busy.set(true);
    call.subscribe({
      next: asset => { this.busy.set(false); this.setAsset(asset); },
      error: err => {
        this.busy.set(false);
        this.error.set(sceneCallErrorText(err, 'Reading the scene failed'));
        this.refreshAsset();
      },
    });
  }

  /** After a refused call: fetch the asset again, so the page shows its current state. */
  private refreshAsset(): void {
    const current = this.asset();
    const project = this.project();
    if (!current || !project) return;
    this.assets.list({ project: project.id }).subscribe({
      next: assets => this.setAsset(assets.find(a => a.id === current.id) ?? current),
      error: () => { /* keep what is shown; the refusal is already said */ },
    });
  }
}

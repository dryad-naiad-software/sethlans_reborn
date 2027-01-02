// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  Component, DestroyRef, HostListener, inject, signal, ElementRef,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Observable, combineLatest, map, tap } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { enteredFields } from './entered-values.util';
import { AdvancedViewComponent } from './advanced-view.component';
import { GuidedViewComponent } from './guided-view.component';
import { ModeSwitchComponent } from './mode-switch.component';
import { NewRenderStore } from './new-render.store';
import { NewProjectMode, dropDraft, readDraft, writeDraft } from './render-draft.util';
import { GroupId, STEP_TITLES, StepId } from './render-form.summary';
import { RenderStarter } from './render-starter.service';
import { SceneGroupComponent } from './scene-group.component';
import { SceneUpload } from './scene-upload.service';
import { SequencePageComponent } from '../new-sequence/sequence-page.component';

/**
 * "New project" (`/projects/new`) and "New render" (`/projects/<id>/new-render`):
 * one form, step by step or all on one page. The step stays in the address.
 */
@Component({
  selector: 'app-new-render-page',
  standalone: true,
  imports: [
    RouterLink, MatButtonModule, MatIconModule, MatProgressSpinnerModule, AdvancedViewComponent, GuidedViewComponent,
    ModeSwitchComponent, SceneGroupComponent, SequencePageComponent,
  ],
  providers: [NewRenderStore, SceneUpload, RenderStarter],
  templateUrl: './new-render-page.component.html',
  styles: [`
    :host { display: block; max-width: 860px; }
    .head { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 10px 16px; margin-bottom: 18px; }
    .title { flex: 1 1 220px; min-width: 0; overflow-wrap: anywhere; }
    h1 { margin: 0; }
    .subtitle { margin: 0; color: var(--dim); }
    .back { display: inline-flex; align-items: center; gap: 4px; color: var(--dim); text-decoration: none; }
    .back:hover { color: var(--ink); text-decoration: underline; }
    .back mat-icon { width: 18px; height: 18px; font-size: 18px; }
  `],
})
export class NewRenderPageComponent {
  protected readonly store = inject(NewRenderStore);
  protected readonly uploads = inject(SceneUpload);
  protected readonly starter = inject(RenderStarter);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly auth = inject(AuthService);
  private readonly dialog = inject(MatDialog);

  protected readonly mode = signal<NewProjectMode>(this.auth.user?.new_project_mode ?? 'guided');
  protected readonly step = signal<StepId | null>(null);
  protected readonly asked = signal<GroupId | null>(null);
  /** The project's id in the route: there is none while a new project is made. */
  protected routeId: string | null = null;
  private loaded?: string;
  private readonly element = inject<ElementRef<HTMLElement>>(ElementRef);
  /** The render's name was refused: its field stays, also while it is being corrected. */
  protected readonly nameAsked = signal(false);
  private started = false;

  constructor() {
    this.store.ready.pipe(takeUntilDestroyed(inject(DestroyRef))).subscribe(() => this.onReady());
    combineLatest([this.route.paramMap, this.route.queryParamMap]).pipe(takeUntilDestroyed()).subscribe(([params, query]) => {
      const step = query.get('step');
      this.step.set(step && Object.hasOwn(STEP_TITLES, step) ? step as StepId : null);
      this.routeId = params.get('id');
      this.open(this.routeId ?? query.get('project'), query.get('from') ?? '');
    });
  }

  private open(projectId: string | null, from: string): void {
    const key = `${this.routeId ?? ''}|${projectId ?? ''}|${from}`;
    if (key === this.loaded) return;
    if (this.loaded !== undefined) {
      if (this.uploads.uploading()) return;
      this.store.reset();
      this.uploads.reset();
      this.starter.refusal.set(null);
      this.nameAsked.set(false);
    }
    this.loaded = key;
    const draft = projectId ? readDraft(projectId, this.auth.user?.username) : {};
    // Only for the same start: another "render again" opens in the usual way.
    if (draft.mode && (draft.from ?? '') === from) this.mode.set(draft.mode);
    this.store.load(projectId, !this.routeId, from);
  }

  /** The scene's read is there: a new render of a project that has its scene starts behind it. */
  private onReady(): void {
    const project = this.store.project();
    if (project?.renderer === 'UNREAL') {
      // People without the right to send Unreal work are not offered it.
      if (!this.auth.canSendUnreal) void this.router.navigate(['/projects', project.id], { replaceUrl: true });
    } else if (!this.routeId && project && !this.store.newProject) {
      // Back after the start: the project is not being made any more.
      void this.router.navigate(['/projects', project.id], { replaceUrl: true });
    } else if (this.routeId && this.step() === null) {
      this.go('what', true);
    }
  }

  protected get unreal(): boolean { return this.store.project()?.renderer === 'UNREAL'; }

  protected get title(): string {
    if (this.unreal) return 'Render sequence';
    if (this.routeId) return 'New render';
    return this.store.addsScene ? 'Add a scene' : 'New project';
  }

  /** What is missing before the render can be set up. */
  protected get sceneNeeds(): string {
    if (this.uploads.uploading() || this.store.busy()) return '';
    const asset = this.store.asset();
    if (asset) return asset.scene_status === 'choose' ? 'Still needed: which .blend to render.' : '';
    return this.uploads.file() ? 'Still needed: the upload of the scene.' : 'Still needed: your scene file.';
  }

  protected get subtitle(): string {
    const project = this.store.project();
    const file = this.store.asset()?.file_name;
    if (this.unreal) return `${project!.name}, Unreal ${project!.engine_build.split('-')[0]}`;
    if (project) return [project.name, file].filter(Boolean).join(', ');
    return this.mode() === 'advanced' ? 'Everything is filled in from your scene. Start right away, or change what you like.' : '';
  }

  protected get sceneText(): string {
    const series = this.store.project()?.blender_version_details?.series;
    return [this.store.asset()?.file_name, series && `Blender ${series}`].filter(Boolean).join(', ');
  }

  protected go(step: StepId, replaceUrl = false): void {
    void this.router.navigate([], { relativeTo: this.route, queryParams: { step }, queryParamsHandling: 'merge', replaceUrl });
  }

  protected upload(): void {
    this.uploads.start(project => {
      if (this.routeId) return;
      this.loaded = `|${project ?? ''}|`;
      void this.router.navigate([], { relativeTo: this.route, queryParams: { project }, replaceUrl: true });
    });
  }

  protected advancedFor(group: GroupId): void {
    this.asked.set(group);
    this.mode.set('advanced');
  }

  protected start(): void {
    const model = this.store.model(), project = this.store.project(), asset = this.store.asset();
    if (!model || !project || !asset) return;
    this.starter.start(model, project.id, asset.id, () => {
      this.started = true;
      dropDraft(project.id);
      void this.router.navigate(['/projects', project.id], { replaceUrl: true });
    }, ({ group }) => {
      if (group === 'what') this.nameAsked.set(true);
      // The step of the field that was refused; advanced opens its group by itself.
      if (this.mode() === 'guided') this.go(group === 'files' ? 'video' : group === 'machines' ? 'check' : group);
    });
  }

  protected cancel(): void {
    const project = this.store.project();
    void this.router.navigate(project ? ['/projects', project.id] : ['/projects']);
  }

  protected remove(): void {
    const data: ConfirmDialogData = {
      title: 'Remove project', confirmText: 'Remove',
      message: `"${this.store.project()?.name}" and its scene are removed.`,
    };
    this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().subscribe((yes: boolean) => {
      if (!yes) return;
      const id = this.store.project()!.id;
      this.store.remove().subscribe({
        next: removed => {
          if (!removed) {
            // The button goes with the refusal; the focus goes to the scene, as for the upload.
            this.element.nativeElement.querySelector<HTMLElement>('.scene-group')?.focus();
            return;
          }
          dropDraft(id);
          void this.router.navigate(['/projects']);
        },
        error: () => this.store.error.set('The project could not be removed.'),
      });
    });
  }

  mayLeave(): boolean | Observable<boolean> {
    if (!this.uploads.uploading()) return true;
    const data: ConfirmDialogData = {
      title: 'Stop the upload?', confirmText: 'Leave',
      message: 'The scene is still being uploaded. If you leave now, the upload stops.',
    };
    return this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(
      map(yes => yes === true), tap(yes => { if (yes) this.uploads.abandon(); }),
    );
  }

  @HostListener('window:beforeunload', ['$event'])
  warn(event: BeforeUnloadEvent): void {
    if (this.uploads.uploading()) event.preventDefault();
  }

  /** A reload keeps what was entered. */
  @HostListener('window:pagehide')
  keep(): void {
    const model = this.store.model(), project = this.store.project(), asset = this.store.asset();
    if (!model || !project || !asset || this.started) return;
    const user = this.auth.user?.username;
    if (!user) return;
    writeDraft(project.id, {
      user, mode: this.mode(), assetId: asset.id, from: this.store.from, renderType: model.renderType,
      values: model.form.getRawValue(), entered: enteredFields(model), sceneRead: model.scene !== null,
      sizeOther: model.sizeOther, samplesOther: model.samplesOther,
    });
  }
}

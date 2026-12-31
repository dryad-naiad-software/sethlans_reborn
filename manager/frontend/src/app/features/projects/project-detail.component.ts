// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  ChangeDetectionStrategy, Component, ElementRef, Injector, afterNextRender, computed, inject, signal, viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar } from '@angular/material/snack-bar';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Subject, catchError, distinctUntilChanged, EMPTY, map, startWith, switchMap } from 'rxjs';
import { Asset, AssetService } from '../../core/services/asset.service';
import { AuthService } from '../../core/services/auth.service';
import { focusKeeper } from '../../shared/keep-focus.util';
import { otherOwner } from '../../shared/owner-text.util';
import { ProjectActionsService } from '../../shared/project-card/project-actions.service';
import { OtherRendersComponent } from '../project-page/other-renders.component';
import { ProjectAboutComponent, sceneNeedsAnswer } from '../project-page/project-about.component';
import { ProjectMenuComponent } from '../project-page/project-menu.component';
import { ProjectPageStore, renderKey } from '../project-page/project-page.store';
import { prefillOf } from '../project-page/render-again.util';
import { ShotRequest, TopRenderComponent } from '../project-page/top-render.component';
import { BlenderRecord } from '../project-page/top-render.data';
import { JobCreateFormComponent } from './job-create-form.component';
import { JobCreateDialogData } from './job-create-form.types';
import { SequenceSubmitDialogComponent, SequenceSubmitDialogData } from './sequence-submit-dialog.component';

/** The page of a project: the render that matters now, large, and its other renders below. */
@Component({
  selector: 'app-project-detail',
  standalone: true,
  imports: [
    RouterLink, MatButtonModule, MatIconModule, MatProgressSpinnerModule, OtherRendersComponent, ProjectAboutComponent,
    ProjectMenuComponent, TopRenderComponent,
  ],
  providers: [ProjectPageStore],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './project-detail.component.html',
  styleUrl: './project-detail.component.scss',
})
export class ProjectDetailComponent {
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly assetService = inject(AssetService);
  private readonly actions = inject(ProjectActionsService);
  private readonly auth = inject(AuthService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);
  private readonly injector = inject(Injector);
  protected readonly store = inject(ProjectPageStore);

  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  private readonly topRender = viewChild(TopRenderComponent);
  private readonly about = viewChild(ProjectAboutComponent);
  protected readonly menu = viewChild(ProjectMenuComponent);
  private readonly keepFocus = focusKeeper(this.heading);
  private readonly assetsAgain = new Subject<void>();
  /** A row was clicked, so its render, which goes to the top, takes the focus. */
  private rowChosen = false;

  protected readonly assets = signal<Asset[] | null>(null);
  protected readonly asset = computed(() => this.assets()?.[0] ?? null);
  protected readonly aboutOpen = signal(false);

  protected readonly unreal = computed(() => this.store.project()?.renderer === 'UNREAL');
  protected readonly sceneAsks = computed(() => sceneNeedsAnswer(this.asset()));
  protected readonly mayResume = computed(() => {
    const project = this.store.project();
    return !!project && this.actions.mayResume(project);
  });
  /** People without the right to send Unreal work are not offered it. */
  protected readonly offersRender = computed(() => !this.unreal() || this.auth.canSendUnreal);
  protected readonly canRender = computed(() => !!this.asset() && this.offersRender() && this.asset()!.scene_status !== 'choose');
  protected readonly newText = computed(() => this.unreal() ? 'Render sequence' : 'New render');
  /** "Blender 4.5, scene lighthouse.blend, by anna". */
  protected readonly subtitle = computed(() => {
    const project = this.store.project();
    if (!project) return '';
    const { blender_version_details: blender, engine_build } = project;
    const asset = this.asset();
    const owner = otherOwner(project, this.auth);
    return [
      blender ? `Blender ${blender.series}` : `Unreal ${engine_build.split('-')[0]}`,
      asset && `${this.unreal() ? 'project' : 'scene'} ${asset.file_name || asset.name}`, owner && `by ${owner}`,
    ].filter(Boolean).join(', ');
  });
  protected readonly emptyText = computed(() => {
    if (this.canRender()) return this.unreal() ? 'Nothing was rendered yet. Send a sequence to start.' : 'Nothing was rendered yet. Make a new render to start.';
    return this.sceneAsks() ? 'Nothing was rendered yet. Choose the scene file above first.' : 'Nothing was rendered yet.';
  });
  /** One at a time, by its key: another render on top starts afresh, a refresh of the same one does not. */
  protected readonly tops = computed(() => {
    const render = this.store.top();
    return render ? [{ key: renderKey(render), render }] : [];
  });

  constructor() {
    this.store.changing.pipe(takeUntilDestroyed()).subscribe(() => this.keepFocus());
    const id$ = this.route.paramMap.pipe(map(params => params.get('id')!), distinctUntilChanged());
    id$.pipe(takeUntilDestroyed()).subscribe(id => {
      this.assets.set(null);
      this.aboutOpen.set(false);
      this.store.projectId.set(id);
    });
    this.route.queryParamMap.pipe(map(params => params.get('render')), takeUntilDestroyed()).subscribe(key => {
      this.keepFocus();
      this.store.wanted.set(key);
      if (this.rowChosen) afterNextRender(() => this.topRender()?.focus(), { injector: this.injector });
      this.rowChosen = false;
    });
    id$.pipe(
      switchMap(project => this.assetsAgain.pipe(startWith(undefined), switchMap(() => this.assetService.list({ project }).pipe(
        catchError(() => {
          this.snackBar.open('The scene of this project could not be read', 'Dismiss', { duration: 5000 });
          return EMPTY;
        }),
      )))),
      takeUntilDestroyed(),
    ).subscribe(assets => this.assets.set(assets));
  }

  /** A click that opens another tab changes nothing here. */
  protected chooseRow(event: MouseEvent): void {
    this.rowChosen = !(event.ctrlKey || event.metaKey || event.shiftKey || event.button);
  }

  protected showAbout(): void {
    this.aboutOpen.set(true);
    afterNextRender(() => this.about()?.focus(), { injector: this.injector });
  }

  /** A scene call answered with the refreshed asset: the form for a new render reads it from here. */
  protected setAsset(asset: Asset): void {
    this.assets.update(assets => (assets ?? []).map(one => one.id === asset.id ? asset : one));
  }

  protected readAssets(): void { this.assetsAgain.next(); }

  protected leave(): void { void this.router.navigate(['/projects']); }

  protected newRender(): void {
    if (this.unreal()) this.openSequence(); else this.openForm();
  }

  protected renderAgain(record: BlenderRecord): void { this.openForm(record); }

  protected newShotVersion({ version, shot }: ShotRequest): void {
    const { asset, map: level, sequence, preset } = version;
    this.openSequence({ asset, map: level, sequence, preset, shots: [shot] });
  }

  private openForm(record?: BlenderRecord): void {
    const project = this.store.project();
    const asset = this.asset();
    if (!project || !asset || this.unreal() || !this.canRender()) return;
    const data: JobCreateDialogData = {
      projectId: project.id, assetId: asset.id, sceneInfo: asset.scene_status === 'ready' ? asset.scene_info : null,
      blenderSeries: project.blender_version_details?.series ?? null, ...(record ? { prefill: prefillOf(record) } : {}),
    };
    this.showResult(this.dialog.open(JobCreateFormComponent, { width: '700px', data }).afterClosed());
  }

  private openSequence(prefill?: SequenceSubmitDialogData['prefill']): void {
    const project = this.store.project();
    if (!project || !this.unreal() || !this.canRender()) return;
    const data: SequenceSubmitDialogData = { project, assets: this.assets() ?? [], ...(prefill ? { prefill } : {}) };
    this.showResult(this.dialog.open(SequenceSubmitDialogComponent, { width: '700px', data }).afterClosed());
  }

  /** A new render was sent: the page starts over with what is current now. */
  private showResult(closed: ReturnType<ReturnType<MatDialog['open']>['afterClosed']>): void {
    closed.subscribe((created: unknown) => {
      if (!created) return;
      this.store.startOver();
      if (this.store.wanted()) void this.router.navigate([], { relativeTo: this.route, queryParams: {} });
    });
  }
}

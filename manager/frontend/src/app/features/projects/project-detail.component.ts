// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy, Component, ElementRef, Injector, afterNextRender, computed, inject, signal, viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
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
import { CardHoldNoticeComponent } from '../project-page/card-hold-notice.component';
import { OtherRendersComponent } from '../project-page/other-renders.component';
import { ProjectAboutComponent, sceneNeedsAnswer } from '../project-page/project-about.component';
import { ProjectMenuComponent } from '../project-page/project-menu.component';
import { ProjectPageStore, renderKey } from '../project-page/project-page.store';
import { ShotRequest, TopRenderComponent } from '../project-page/top-render.component';
import { BlenderRecord } from '../project-page/top-render.data';
import { earlierKey } from '../new-render/earlier-render.service';

/** The page of a project: the render that matters now, large, and its other renders below. */
@Component({
  selector: 'app-project-detail',
  standalone: true,
  imports: [
    RouterLink, MatButtonModule, MatIconModule, MatProgressSpinnerModule, CardHoldNoticeComponent, OtherRendersComponent,
    ProjectAboutComponent, ProjectMenuComponent, TopRenderComponent,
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
  /** The project was left before its scene was there. An Unreal project gets its files from the editor. */
  protected readonly sceneMissing = computed(() => !this.unreal() && this.assets()?.length === 0);
  protected readonly sceneBroken = computed(() => this.asset()?.scene_status === 'failed');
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
    if (this.sceneMissing()) return 'This project has no scene yet.';
    if (this.sceneBroken()) return 'The scene could not be read. Read it again above, or make a new project with a good file.';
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
        catchError((error: HttpErrorResponse) => {
          // A project that is gone is refused as a filter; the page itself says that it is gone.
          if (error.status === 400 || error.status === 404) return EMPTY;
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

  protected newRender(): void { this.openPage(); }

  protected renderAgain(record: BlenderRecord): void { this.openPage({ from: earlierKey(record) }); }

  /** One shot of an earlier version again. */
  protected newShotVersion({ version, shot }: ShotRequest): void { this.openPage({ version: version.id, shot }); }

  private openPage(queryParams: Record<string, string | number> = {}): void {
    const project = this.store.project();
    if (!project || !this.canRender()) return;
    void this.router.navigate(['/projects', project.id, 'new-render'], { queryParams });
  }
}

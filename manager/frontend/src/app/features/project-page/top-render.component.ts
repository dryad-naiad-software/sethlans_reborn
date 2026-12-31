// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, ElementRef, computed, inject, input, output, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { take } from 'rxjs';
import { ProjectRender } from '../../core/services/project-renders.service';
import { SequenceSubmission } from '../../core/services/sequence.types';
import { AnimationVideosComponent } from '../projects/animation-videos.component';
import { RenderFactsComponent } from './render-facts.component';
import { RenderPartsComponent } from './render-parts.component';
import { RenderSettingsComponent } from './render-settings.component';
import { RenderStageComponent } from './render-stage.component';
import { SequencePanelComponent } from './sequence-panel.component';
import { BlenderRecord, TopRenderData } from './top-render.data';

type Panel = 'parts' | 'shots' | 'videos' | 'settings';

/** What "New version of this shot" asks the project page to open. */
export interface ShotRequest { version: SequenceSubmission; shot: string; }

const PANELS: Record<ProjectRender['kind'], Panel[]> = {
  animation: ['parts', 'videos', 'settings'], tiled: ['parts', 'settings'], single: ['settings'], sequence: ['shots'],
};

/** The render on top of the page: picture and facts, and below them what is read only when somebody opens it. */
@Component({
  selector: 'app-top-render',
  standalone: true,
  imports: [
    MatButtonModule, AnimationVideosComponent, RenderFactsComponent, RenderPartsComponent, RenderSettingsComponent,
    RenderStageComponent, SequencePanelComponent,
  ],
  providers: [TopRenderData],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <app-render-stage [render]="render()" [pictures]="data.pictures()" [version]="data.version()" />
      <app-render-facts [render]="render()" [projectId]="projectId()" [projectPaused]="projectPaused()" [mayResume]="mayResume()"
        [version]="data.version()" [job]="data.job()" [againText]="canRender() && render().kind !== 'sequence' ? 'Render again with changes' : ''"
        (changed)="refresh()" (projectResumed)="projectResumed.emit()" (again)="renderAgain()" />
      <div class="more">
        @for (panel of panels(); track panel) {
          <button mat-button type="button" class="toggle" [attr.data-panel]="panel" [attr.aria-expanded]="opened().has(panel)"
                  (click)="toggle(panel)">{{ text(panel) }}</button>
        }
      </div>
      @for (panel of panels(); track panel) {
        @if (opened().has(panel)) {
          <div class="panel-body" role="region" [attr.aria-label]="text(panel)">
            @switch (panel) {
              @case ('parts') { <app-render-parts [render]="render()" [projectId]="projectId()" (changed)="refresh()" /> }
              @case ('shots') {
                @if (data.version(); as version) {
                  <app-sequence-panel [version]="version" (changed)="refresh()" (newVersion)="shotRequested.emit({ version, shot: $event })" />
                } @else { <p class="quiet">Loading...</p> }
              }
              @case ('videos') {
                @if (data.animation(); as animation) { <app-animation-videos [animation]="animation" /> } @else { <p class="quiet">Loading...</p> }
              }
              @case ('settings') {
                @if (data.record(); as record) { <app-render-settings [record]="record" /> } @else { <p class="quiet">Loading...</p> }
              }
            }
          </div>
        }
      }
    </section>
  `,
  styles: [`
    .card {
      display: grid; grid-template-columns: minmax(0, 1fr) 330px; overflow: hidden;
      border: 1px solid var(--line); border-radius: 8px; background: var(--card);
    }
    .more { grid-column: 1 / -1; display: flex; flex-wrap: wrap; gap: 4px; padding: 6px 12px; border-top: 1px solid var(--line); }
    .toggle[aria-expanded='true'] { background: var(--track); }
    .panel-body { grid-column: 1 / -1; min-width: 0; padding: 14px 22px 18px; border-top: 1px solid var(--line); }
    .quiet { color: var(--dim); }
    @media (max-width: 899.98px) {
      .card { grid-template-columns: minmax(0, 1fr); }
      .panel-body { padding: 14px 16px 18px; }
    }
  `],
})
export class TopRenderComponent {
  protected readonly data = inject(TopRenderData);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  readonly render = input.required<ProjectRender>();
  readonly projectId = input.required<string>();
  readonly projectPaused = input(false);
  readonly mayResume = input(false);
  /** A new render can be made of this project's scene. */
  readonly canRender = input(false);

  /** Something was done; the page reads its list again. */
  readonly changed = output<void>();
  readonly projectResumed = output<void>();
  readonly againRequested = output<BlenderRecord>();
  readonly shotRequested = output<ShotRequest>();

  protected readonly panels = computed(() => PANELS[this.render().kind]);
  protected readonly opened = signal<ReadonlySet<Panel>>(new Set());

  constructor() { this.data.connect(this.render, this.projectId); }

  /** For a render somebody has just asked for. */
  focus(): void { this.host.querySelector<HTMLElement>('h2')?.focus(); }

  protected text(panel: Panel): string {
    switch (panel) {
      case 'parts': return this.render().kind === 'tiled' ? 'Show every tile' : 'Show every frame';
      case 'shots': return 'Shots, video and sound';
      case 'videos': return 'Videos';
      case 'settings': return 'Settings';
    }
  }

  protected toggle(panel: Panel): void {
    const opened = new Set(this.opened());
    if (!opened.delete(panel)) opened.add(panel);
    this.opened.set(opened);
    this.data.wantsRecord.set(opened.has('videos') || opened.has('settings'));
    this.data.wantsShots.set(opened.has('shots'));
  }

  protected refresh(): void {
    this.data.invalidate();
    this.changed.emit();
  }

  protected renderAgain(): void {
    this.data.recordOf(this.render())?.pipe(take(1))
      .subscribe({ next: record => this.againRequested.emit(record), error: () => this.changed.emit() });
  }
}

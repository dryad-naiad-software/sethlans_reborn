// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, ElementRef, computed, inject, input, output } from '@angular/core';
import { Asset } from '../../core/services/asset.service';
import { ProjectDetail } from '../../core/services/project.service';
import { dayAndTime } from '../../shared/time-text.util';
import { ProjectSceneSectionComponent } from '../projects/project-scene-section.component';
import { UnrealMeasurementKeysComponent } from '../projects/unreal-measurement-keys.component';

/** Whether the scene waits for somebody: a file to choose, a reading that failed, or files outside its folder. */
export function sceneNeedsAnswer(asset: Asset | null): boolean {
  if (!asset) return false;
  const { scene_status: status, scene_info: info } = asset;
  return status === 'choose' || status === 'failed' || !!info?.outside_files?.length || !!info?.outside_unchecked;
}

/** The scene of a Blender project or the memory tests of an Unreal one; `full` with the project's own dates. */
@Component({
  selector: 'app-project-about',
  standalone: true,
  imports: [ProjectSceneSectionComponent, UnrealMeasurementKeysComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (full()) {
      <h2 tabindex="-1">{{ project().renderer === 'UNREAL' ? 'Project details' : 'Scene details' }}</h2>
      <p>{{ facts() }}</p>
    }
    @if (asset(); as scene) {
      @if (scene.scene_status) {
        <app-project-scene-section [asset]="scene" [opened]="full()" [blenderSeries]="project().blender_version_details?.series ?? null"
          (assetChange)="assetChange.emit($event)" (stale)="stale.emit()" />
      }
    }
    @if (full()) {
      <app-unreal-measurement-keys [keys]="project().unreal_measurement?.keys ?? null" />
    }
  `,
  styles: [`
    :host { display: block; margin-bottom: 20px; }
    h2 { margin: 0; }
    h2:focus { outline: none; }
    p { margin: 0 0 8px; color: var(--dim); }
  `],
})
export class ProjectAboutComponent {
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  readonly project = input.required<ProjectDetail>();
  readonly asset = input<Asset | null>(null);
  readonly full = input(false);

  readonly assetChange = output<Asset>();
  readonly stale = output<void>();

  focus(): void { this.host.querySelector<HTMLElement>('h2')?.focus(); }

  protected readonly facts = computed(() => {
    const { blender_version_details: blender, engine_build, created_at } = this.project();
    return `${blender ? `Blender ${blender.resolved_version}` : `Unreal ${engine_build}`}, created ${dayAndTime(created_at)}`;
  });
}

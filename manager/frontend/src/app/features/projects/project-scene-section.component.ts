// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject, input, output, signal } from '@angular/core';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { Observable } from 'rxjs';
import { Asset, AssetService } from '../../core/services/asset.service';
import { SceneReadPanelComponent, sceneCallErrorText } from './scene-read-panel.component';

const STATUS_TEXT: Record<string, string> = {
  ready: 'ready', choose: 'choose the .blend', failed: 'read failed',
};

/**
 * The project page's scene (Blender scenes SC-FM-1, after the upload
 * dialog): a `choose` or `failed` scene can be fixed here at any time; a
 * `ready` scene shows its summary, collapsed. Each call answers with the
 * refreshed asset, which goes to the parent through `assetChange`; a
 * refused call asks the parent to fetch the asset again (`stale`).
 */
@Component({
  selector: 'app-project-scene-section',
  standalone: true,
  imports: [MatExpansionModule, MatProgressBarModule, MatSnackBarModule, SceneReadPanelComponent],
  template: `
    <mat-expansion-panel class="scene-section" [expanded]="opened() || asset().scene_status !== 'ready'">
      <mat-expansion-panel-header>
        <mat-panel-title>Scene: {{ asset().file_name || asset().name }}</mat-panel-title>
        <mat-panel-description>{{ statusText() }}</mat-panel-description>
      </mat-expansion-panel-header>
      <app-scene-read-panel [asset]="asset()" [busy]="busy()"
        [blenderSeries]="blenderSeries()"
        (chooseBlend)="chooseBlend($event)" (readAgain)="readAgain()" />
      @if (busy()) {
        <p class="reading">Reading the scene…</p>
        <mat-progress-bar mode="indeterminate" />
      }
    </mat-expansion-panel>
  `,
  styles: [`
    .scene-section { margin: 8px 0; }
    .reading { margin: 8px 0 4px; }
  `],
})
export class ProjectSceneSectionComponent {
  private readonly assetService = inject(AssetService);
  private readonly snackBar = inject(MatSnackBar);

  readonly asset = input.required<Asset>();
  /** The project's Blender series, for the version error. */
  readonly blenderSeries = input<string | null>(null);

  /** Open also when nothing is asked. */
  readonly opened = input(false);

  readonly assetChange = output<Asset>();
  readonly stale = output<void>();

  readonly busy = signal(false);

  statusText(): string {
    const { scene_status: status, scene_info: info } = this.asset();
    if (status === 'ready' && (info?.outside_files?.length || info?.outside_unchecked)) return 'names files outside its folder';
    return STATUS_TEXT[status] ?? '';
  }

  chooseBlend(blendPath: string): void {
    this.call(this.assetService.chooseBlend(this.asset().id, blendPath));
  }

  readAgain(): void {
    this.call(this.assetService.readScene(this.asset().id));
  }

  private call(request: Observable<Asset>): void {
    this.busy.set(true);
    request.subscribe({
      next: (asset) => { this.busy.set(false); this.assetChange.emit(asset); },
      error: (err) => {
        this.busy.set(false);
        this.snackBar.open(sceneCallErrorText(err, 'Reading the scene failed'), 'Dismiss', { duration: 5000 });
        this.stale.emit();
      },
    });
  }
}

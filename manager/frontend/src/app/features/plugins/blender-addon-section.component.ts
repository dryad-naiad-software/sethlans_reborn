// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, OnDestroy, OnInit, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Subscription } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { BLENDER_ADDON_URL, BlenderClientService } from '../../core/services/blender-client.service';

/**
 * The Blender section of the Plugins page: the add-on's version, its
 * download (a plain link, so the browser saves the zip; shown only once
 * the version is known), the install steps and the link to the Connect
 * Blender page.
 */
@Component({
  selector: 'app-blender-addon-section',
  standalone: true,
  imports: [RouterLink, MatButtonModule, MatIconModule],
  template: `
    <section class="plugin panel padded">
      <h2>Blender add-on</h2>
      <p class="version">
        @if (loadingVersion) {
          Version: …
        } @else if (version) {
          Version: {{ version }}
        } @else if (unavailable) {
          The add-on is not available on this manager.
        } @else {
          Version: unknown
        }
      </p>
      @if (version) {
        <a mat-raised-button color="primary" class="download" [href]="downloadUrl" download>
          <mat-icon>download</mat-icon>
          Download
        </a>
      }
      <p class="steps">
        Needs Blender 4.2 or newer. In Blender: Edit &gt; Preferences &gt; Get Extensions,
        open the menu at the top right, choose Install from Disk, and pick the downloaded zip.
        Then open Output Properties &gt; Sethlans.
      </p>
      <p>
        <a routerLink="/connect-blender" class="connect-link">Installed it? Connect Blender</a>
      </p>
    </section>
  `,
  styles: [`
    .plugin { max-width: 820px; box-sizing: border-box; }
    h2 { margin-top: 0; }
    .version { color: var(--dim); }
    .steps { margin-top: 16px; }
  `],
})
export class BlenderAddonSectionComponent implements OnInit, OnDestroy {
  private readonly service = inject(BlenderClientService);
  private versionSub?: Subscription;

  readonly downloadUrl = BLENDER_ADDON_URL;
  version: string | null = null;
  loadingVersion = true;
  /** The manager refused the download (for example 503: the add-on is not part of this install). */
  unavailable = false;

  ngOnInit(): void {
    this.versionSub = this.service.addonVersion().subscribe({
      next: version => {
        this.version = version;
        this.loadingVersion = false;
      },
      error: () => {
        this.unavailable = true;
        this.loadingVersion = false;
      },
    });
  }

  ngOnDestroy(): void {
    this.versionSub?.unsubscribe();
  }
}

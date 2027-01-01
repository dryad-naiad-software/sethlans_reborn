// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { Component, ElementRef, OnDestroy, OnInit, inject, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Subscription } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { BLENDER_ADDON_URL, BlenderClientService } from '../../core/services/blender-client.service';
import { focusKeeper } from '../../shared/keep-focus.util';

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
      <h2 #heading tabindex="-1">Blender add-on</h2>
      <p class="version">
        @if (loadingVersion) {
          Version: …
        } @else if (version) {
          Version: {{ version }}
        } @else if (unavailable) {
          The add-on is not available on this manager.
        } @else if (failed) {
          <span class="failed" role="alert">The add-on could not be read.</span>
        } @else {
          Version: unknown
        }
      </p>
      @if (failed) {
        <button mat-stroked-button type="button" class="try-again" (click)="load()">Try again</button>
      }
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
    .failed { color: var(--bad); }
    .steps { margin-top: 16px; }
  `],
})
export class BlenderAddonSectionComponent implements OnInit, OnDestroy {
  private readonly service = inject(BlenderClientService);
  private versionSub?: Subscription;

  readonly downloadUrl = BLENDER_ADDON_URL;
  version: string | null = null;
  loadingVersion = true;
  /** 503: the add-on is not part of this install. */
  unavailable = false;
  /** No answer, or another refusal: asking again may help. */
  failed = false;
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  private readonly keepFocus = focusKeeper(this.heading);

  ngOnInit(): void { this.load(); }

  load(): void {
    this.versionSub?.unsubscribe();
    this.versionSub = this.service.addonVersion().subscribe({
      next: version => {
        this.settled();
        this.version = version;
      },
      error: (error: unknown) => {
        this.settled();
        this.unavailable = error instanceof HttpErrorResponse && error.status === 503;
        this.failed = !this.unavailable;
      },
    });
  }

  private settled(): void {
    this.keepFocus();
    this.loadingVersion = this.unavailable = this.failed = false;
  }

  ngOnDestroy(): void {
    this.versionSub?.unsubscribe();
  }
}

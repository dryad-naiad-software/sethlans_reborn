// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { Component, ElementRef, OnDestroy, OnInit, inject, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Subscription } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { UnrealPluginList, UnrealPluginService } from '../../core/services/unreal-plugin.service';
import { focusKeeper } from '../../shared/keep-focus.util';
import { formatSize, osLabel } from './plugins-text.util';

/**
 * The Unreal section of the Plugins page (UP-WEB-1): the plugin's version,
 * one row per engine and OS (a plain download link, size and SHA-256, or
 * "Not built"), the install steps and the link to the Connect Unreal page.
 */
@Component({
  selector: 'app-unreal-plugin-section',
  standalone: true,
  imports: [RouterLink, MatButtonModule],
  template: `
    <section class="plugin panel padded">
      <h2 #heading tabindex="-1">Unreal Engine plugin</h2>
      <p class="version">
        @if (loading) {
          Version: …
        } @else if (list) {
          Version: {{ list.version }}
        } @else if (failed) {
          <span class="failed" role="alert">The Unreal plugin could not be read.</span>
        } @else {
          The Unreal plugin is not available on this manager.
        }
      </p>
      @if (failed) {
        <button mat-stroked-button type="button" class="try-again" (click)="load()">Try again</button>
      }
      @for (engine of list?.engines ?? []; track engine.engine) {
        <h3>Unreal Engine {{ engine.engine }}</h3>
        @for (build of engine.builds; track build.os) {
          <div class="build">
            <span class="os">{{ osLabel(build.os) }}</span>
            @if (build.ready) {
              <a mat-stroked-button class="download" [href]="service.downloadUrl(engine.engine, build.os)" download
                [attr.aria-label]="'Download for ' + osLabel(build.os)">
                Download
              </a>
              <span class="size">{{ formatSize(build.size ?? 0) }}</span>
              <code class="sha256">{{ build.sha256 }}</code>
            } @else {
              <span class="not-built">Not built for this manager version yet.</span>
            }
          </div>
        }
      }
      <p class="steps">
        Close the Unreal editor. Unzip the folder <code>SethlansUnreal</code> into
        <code>&lt;UE_5.8&gt;/Engine/Plugins/Marketplace/</code> (every project; may need administrator
        rights) or into your project's <code>Plugins</code> folder (that project only; Sethlans never
        sends it to the farm). Start the editor; the plugin is on by default. A project that turns
        engine plugins off by default (<code>DisableEnginePluginsByDefault</code> in its
        <code>.uproject</code>) needs the project-level install. Open Tools &gt; Sethlans. If the
        editor says engine modules cannot be compiled after an engine-wide install, delete the
        <code>SethlansUnreal</code> folder again: the zip does not match this engine (another hotfix,
        or another OS's zip).
      </p>
      <p>
        <a routerLink="/connect-unreal" class="connect-link">Installed it? Connect Unreal</a>
      </p>
    </section>
  `,
  styles: [`
    .plugin { max-width: 820px; box-sizing: border-box; margin-top: 20px; }
    h2 { margin-top: 0; }
    .version { color: var(--dim); }
    .build { display: flex; flex-wrap: wrap; align-items: center; gap: 16px; margin: 8px 0; }
    .os { min-width: 80px; }
    .sha256 { font-family: Consolas, 'Courier New', monospace; font-size: 13px; word-break: break-all; }
    .failed { color: var(--bad); }
    .steps { margin-top: 16px; }
  `],
})
export class UnrealPluginSectionComponent implements OnInit, OnDestroy {
  readonly service = inject(UnrealPluginService);
  private sub?: Subscription;

  readonly formatSize = formatSize;
  readonly osLabel = osLabel;
  list: UnrealPluginList | null = null;
  loading = true;
  /** No answer, or a refusal other than 503 (not part of this install): asking again may help. */
  failed = false;
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  private readonly keepFocus = focusKeeper(this.heading);

  ngOnInit(): void { this.load(); }

  load(): void {
    this.sub?.unsubscribe();
    this.sub = this.service.list().subscribe({
      next: list => {
        this.settled();
        this.list = list;
      },
      error: (error: unknown) => {
        this.settled();
        this.failed = !(error instanceof HttpErrorResponse && error.status === 503);
      },
    });
  }

  private settled(): void {
    this.keepFocus();
    this.loading = this.failed = false;
  }

  ngOnDestroy(): void {
    this.sub?.unsubscribe();
  }
}

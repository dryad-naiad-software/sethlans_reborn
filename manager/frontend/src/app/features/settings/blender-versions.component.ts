// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, DestroyRef, ElementRef, OnInit, computed, inject, signal, viewChild } from '@angular/core';
import { DatePipe } from '@angular/common';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Observable, map, switchMap } from 'rxjs';
import { isForbidden, refusalText } from '../../core/services/refusal-text.util';
import { SupportedVersion, SupportedVersionService } from '../../core/services/supported-version.service';
import { asked } from '../../shared/ask.util';
import { focusKeeper } from '../../shared/keep-focus.util';
import { Running } from '../../shared/running';
import { AddVersionComponent } from './add-version.component';
import { removeText } from './remove-text.util';

/** The Blender versions the farm keeps ready, and which one new projects start with. */
@Component({
  selector: 'app-blender-versions',
  standalone: true,
  imports: [DatePipe, MatButtonModule, MatProgressSpinnerModule, AddVersionComponent],
  template: `
    <div class="page-head">
      <div>
        <h1 #heading tabindex="-1">Blender versions</h1>
        <p class="sentence">Every machine gets these. New projects start with the default.</p>
      </div>
    </div>
    <p class="page-error" role="alert">
      @if (unread()) {
        The versions could not be read. <button mat-button type="button" class="again" (click)="load()">Try again</button>
      }
    </p>
    @if (loading()) { <mat-spinner diameter="40" /> }
    @if (versions(); as list) {
      <ul class="panel versions" role="list" aria-label="Blender versions">
        @for (version of list; track version.id) {
          <li class="version">
            <div class="about">
              <span class="row-name">Blender {{ version.series }}</span>
              @if (version.is_default) { <span class="default">Default</span> }
              <span class="row-more">{{ version.resolved_version }}, added {{ version.added_at | date:'mediumDate' }}</span>
            </div>
            <div class="answers">
              @if (!version.is_default) {
                <button mat-stroked-button type="button" class="make-default" disabledInteractive [disabled]="busy(version)"
                        [attr.aria-label]="'Make Blender ' + version.series + ' the default'" (click)="makeDefault(version)">Make default</button>
              }
              <!-- The server refuses to remove the only one. -->
              @if (list.length > 1) {
                <button mat-stroked-button type="button" class="remove mat-warn" disabledInteractive [disabled]="busy(version)"
                        [attr.aria-label]="'Remove Blender ' + version.series" (click)="remove(version)">Remove</button>
              }
            </div>
          </li>
        } @empty {
          <li class="none">No version yet. Add one, or no Blender render can start.</li>
        }
      </ul>
      <h2>Add a version</h2>
      <app-add-version (added)="added($event)" />
    }
  `,
  styles: [`
    .page-error { min-height: 20px; margin: 0; color: var(--bad); }
    .versions, app-add-version { display: block; box-sizing: border-box; max-width: 820px; }
    .version { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px 16px; }
    .row-more { display: block; }
    .default { margin-left: 10px; color: var(--go); font-size: 13px; font-weight: 600; }
    .answers { display: flex; flex-wrap: wrap; gap: 14px; }
  `],
})
export class BlenderVersionsComponent implements OnInit {
  private readonly service = inject(SupportedVersionService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);
  private readonly destroyRef = inject(DestroyRef);
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  private readonly keepFocus = focusKeeper(this.heading);
  private readonly adding = viewChild(AddVersionComponent);
  private readonly running = new Running<number>();

  /** The oldest first; null until they are known. */
  protected readonly versions = signal<readonly SupportedVersion[] | null>(null);
  protected readonly loading = computed(() => !this.versions() && !this.unread());
  protected readonly unread = signal(false);

  ngOnInit(): void { this.load(); }

  protected busy(version: SupportedVersion): boolean { return this.running.has(version.id); }

  protected load(): void {
    this.service.list().pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: versions => {
        this.unread.set(false);
        this.keepFocus();
        this.versions.set([...versions].sort((a, b) => a.major - b.major || a.minor - b.minor));
      },
      error: () => this.unread.set(true),
    });
  }

  protected added(version: SupportedVersion): void {
    this.say(`Blender ${version.series} was added.`);
    this.load();
  }

  protected makeDefault(version: SupportedVersion): void {
    this.run(version, this.service.setDefault(version.id), () => `New projects start with Blender ${version.series} now.`);
  }

  /** The server first says what removing it changes; the question is about that. */
  protected remove(version: SupportedVersion): void {
    this.run(version, this.service.previewDelete(version.id), undefined, preview =>
      asked(this.dialog, {
        title: `Remove Blender ${version.series}?`, confirmText: 'Remove', message: removeText(version, preview),
      }).subscribe(() => this.run(
        version, this.service.confirmDelete(version.id), () => `Blender ${version.series} was removed.`,
        () => this.adding()?.load(),
      )));
  }

  private run<T>(version: SupportedVersion, call: Observable<T>, said?: () => string, then?: (answer: T) => void): void {
    if (this.busy(version)) return;
    call.pipe(this.running.during(version.id)).subscribe({
      next: answer => {
        if (said) { this.say(said()); this.load(); }
        then?.(answer);
      },
      error: err => {
        if (isForbidden(err)) return; // the interceptor already says what it means
        this.say(refusalText(err, 'That did not work. Try again.'));
        this.load();
      },
    });
  }

  private say(text: string): void { this.snackBar.open(text, 'Dismiss', { duration: 5000 }); }
}

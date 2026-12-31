// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, DestroyRef, ElementRef, OnInit, inject, output, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { Subscription, repeat, takeWhile } from 'rxjs';
import { SupportedVersion, SupportedVersionService } from '../../core/services/supported-version.service';
import { focusKeeper } from '../../shared/keep-focus.util';
import { SaveState } from './save-state';

const ASK_AGAIN_MS = 3000;

/** Adds a Blender version: the newest one of the series picked here. */
@Component({
  selector: 'app-add-version',
  standalone: true,
  imports: [FormsModule, MatButtonModule, MatFormFieldModule, MatSelectModule],
  template: `
    <h2 #heading tabindex="-1">Add a version</h2>
    <form class="panel add-form" (ngSubmit)="add()">
      <mat-form-field subscriptSizing="dynamic">
        <mat-label>Series</mat-label>
        <mat-select name="series" [ngModel]="picked()" (ngModelChange)="picked.set($event)" [disabled]="!series().length">
          @for (name of series(); track name) { <mat-option [value]="name">Blender {{ name }}</mat-option> }
        </mat-select>
      </mat-form-field>
      <button mat-raised-button color="primary" type="submit" class="add-version" disabledInteractive
              [disabled]="!picked() || state.saving()">Add</button>
      <p class="hint" role="status">
        @if (state.saving()) { Adding Blender {{ picked() }}. }
        @else if (reading()) { The list of versions is being fetched. }
        @else if (!unread() && !series().length) { No other version was found. If you expect one, check the manager's internet connection and open this page again. }
        @else { The farm gets the newest version of the series. }
      </p>
      <p class="problem" role="alert">
        @if (unread()) {
          The list of versions could not be read. <button mat-button type="button" class="again" (click)="load()">Try again</button>
        } @else { {{ state.failed() }} }
      </p>
    </form>
  `,
  styles: [`
    h2 { outline: none; }
    .add-form { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 16px; padding: 16px 20px; }
    mat-form-field { width: 200px; }
    .hint { flex: 1 1 200px; margin: 0; color: var(--dim); font-size: 13px; }
    .problem { flex-basis: 100%; margin: 0; color: var(--bad); }
    .problem:empty { display: none; }
  `],
})
export class AddVersionComponent implements OnInit {
  private readonly service = inject(SupportedVersionService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  private readonly keepFocus = focusKeeper(this.heading);
  private asking?: Subscription;

  readonly added = output<SupportedVersion>();

  protected readonly state = new SaveState();
  protected readonly series = signal<readonly string[]>([]);
  protected readonly picked = signal('');
  /** The manager is still fetching the list itself. */
  protected readonly reading = signal(true);
  protected readonly unread = signal(false);

  ngOnInit(): void { this.load(); }

  /** Reads the series that can be added; asks again while the manager is still fetching them. */
  load(): void {
    this.asking?.unsubscribe();
    this.asking = this.service.availableSeries().pipe(
      repeat({ delay: ASK_AGAIN_MS }),
      takeWhile(answer => !answer.cache_ready, true),
      takeUntilDestroyed(this.destroyRef),
    ).subscribe({
      next: answer => {
        this.keepFocus(); // "Try again" goes
        this.unread.set(false);
        this.series.set(answer.series);
        this.reading.set(!answer.cache_ready);
        if (!answer.series.includes(this.picked())) this.picked.set('');
      },
      error: () => { this.reading.set(false); this.unread.set(true); },
    });
  }

  protected add(): void {
    if (!this.picked() || this.state.saving()) return;
    this.service.create(this.picked()).pipe(this.state.follow()).subscribe({
      next: version => { this.picked.set(''); this.added.emit(version); this.load(); },
      error: () => undefined, // the form says why
    });
  }
}

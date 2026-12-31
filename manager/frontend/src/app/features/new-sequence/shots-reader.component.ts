// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, OnChanges, OnDestroy, OnInit, SimpleChanges, inject, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { Subscription, switchMap, takeWhile } from 'rxjs';
import { SequenceService, sequenceErrorText } from '../../core/services/sequence.service';
import { DiscoveryKey, SequenceDiscovery } from '../../core/services/sequence.types';

/**
 * "Read shots" (FR-SU-2): starts or reuses a reading, asks every 3 s until it
 * has ended, then lists the shots with tick boxes (all ticked, or only
 * `preselect`). Shot names and warnings come from the Unreal project, so they
 * are shown as text only (FR-SU-4b).
 */
@Component({
  selector: 'app-shots-reader',
  standalone: true,
  imports: [MatButtonModule, MatCheckboxModule, MatProgressBarModule],
  template: `
    <button mat-stroked-button type="button" class="read-shots" disabledInteractive (click)="read()"
      [disabled]="!key() || reading">Read shots</button>
    <p class="hint">A machine reads the shots from your project; then you can choose single shots.</p>
    <div role="status">
      @if (reading) {
        <p class="discovery-status">{{ discovery?.status === 'RUNNING' ? 'A machine is reading the shots…'
          : 'Waiting for a machine to read the shots…' }}</p>
      }
    </div>
    @if (reading) { <mat-progress-bar mode="indeterminate" aria-label="Reading the shots" /> }
    @if (problem || discovery?.error_message; as text) { <p class="bad-text discovery-error" role="alert">{{ text }}</p> }
    @for (warning of discovery?.warnings ?? []; track $index) {
      <p class="discovery-warning" role="note">{{ warning }}</p>
    }
    @if (discovery?.status === 'DONE') {
      <p class="playback">Frames {{ discovery?.playback_start }} to {{ lastFrame() }}</p>
      <ul class="shots">
        @for (shot of discovery?.shots ?? []; track shot.index) {
          <li>
            <mat-checkbox [checked]="ticked.has(shot.name)" (change)="toggle(shot.name, $event.checked)">
              {{ shot.name }} ({{ shot.start }}-{{ shot.end - 1 }})
            </mat-checkbox>
          </li>
        }
      </ul>
    }
  `,
  styles: [`
    :host { display: block; margin-bottom: 14px; }
    .hint { margin: 6px 0; }
    .shots { list-style: none; padding: 0; margin: 4px 0; max-height: 220px; overflow: auto; overflow-wrap: anywhere; }
    .discovery-warning { color: var(--hold); }
  `],
})
export class ShotsReaderComponent implements OnInit, OnChanges, OnDestroy {
  private readonly sequences = inject(SequenceService);
  private first?: ReturnType<typeof setTimeout>;
  private sub?: Subscription;

  /** What to read; `null` while the map, sequence or preset is missing. */
  readonly key = input<DiscoveryKey | null>(null);
  /** Names to tick when the shots arrive; `null` ticks all. */
  readonly preselect = input<string[] | null>(null);
  /** Read at once, without the button. */
  readonly autoRead = input(false);
  readonly discoveryChange = output<SequenceDiscovery | null>();
  readonly selectedChange = output<string[]>();

  discovery: SequenceDiscovery | null = null;
  ticked = new Set<string>();
  reading = false;
  problem = '';
  private shownKey = '';

  ngOnInit(): void {
    // Not at once: reading changes what the page around shows. A timer keeps the answers in Angular's zone.
    if (this.autoRead()) this.first = setTimeout(() => this.read());
  }

  /** Another map, sequence or preset: what was read belongs to the old one. */
  ngOnChanges(changes: SimpleChanges): void {
    if (!changes['key']) return;
    const key = JSON.stringify(this.key());
    if (key === this.shownKey) return;
    if (!changes['key'].firstChange) this.reset();
    this.shownKey = key;
  }

  ngOnDestroy(): void {
    clearTimeout(this.first);
    this.sub?.unsubscribe();
  }

  lastFrame(): number | null {
    const end = this.discovery?.playback_end;
    return end === null || end === undefined ? null : end - 1;
  }

  read(): void {
    const key = this.key();
    if (!key || this.reading) return;
    this.reset();
    this.reading = true;
    const failed = (error: unknown): void => { this.problem = sequenceErrorText(error, 'The shots could not be read'); };
    this.sub = this.sequences.discover(key).pipe(
      switchMap(first => this.sequences.pollDiscovery(first.id, failed)),
      takeWhile(d => d.status !== 'DONE' && d.status !== 'ERROR', true),
    ).subscribe({
      next: d => this.show(d),
      error: (error: unknown) => { this.reading = false; failed(error); },
      complete: () => { this.reading = false; },
    });
  }

  toggle(name: string, checked: boolean): void {
    if (checked) this.ticked.add(name); else this.ticked.delete(name);
    this.emitSelected();
  }

  private reset(): void {
    this.sub?.unsubscribe();
    this.reading = false;
    this.problem = '';
    if (this.discovery) {
      this.discovery = null;
      this.ticked = new Set();
      this.discoveryChange.emit(null);
      this.selectedChange.emit([]);
    }
  }

  private show(discovery: SequenceDiscovery): void {
    this.problem = '';
    this.discovery = discovery;
    if (discovery.status === 'DONE') {
      const names = (discovery.shots ?? []).map(s => s.name);
      const wanted = this.preselect();
      this.ticked = new Set(wanted ? names.filter(n => wanted.includes(n)) : names);
      this.emitSelected();
    }
    this.discoveryChange.emit(discovery);
  }

  private emitSelected(): void {
    const order = (this.discovery?.shots ?? []).map(s => s.name);
    this.selectedChange.emit(order.filter(n => this.ticked.has(n)));
  }
}

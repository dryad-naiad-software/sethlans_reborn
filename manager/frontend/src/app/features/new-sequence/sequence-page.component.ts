// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  Component, ElementRef, HostListener, Injector, OnInit, afterNextRender, inject, input, signal,
} from '@angular/core';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar } from '@angular/material/snack-bar';
import { ActivatedRoute, Router } from '@angular/router';
import { Observable, catchError, map, of, switchMap } from 'rxjs';
import { Asset } from '../../core/services/asset.service';
import { Project } from '../../core/services/project.service';
import { AuthService } from '../../core/services/auth.service';
import { SequenceService } from '../../core/services/sequence.service';
import { keep, takeKept } from './sequence-draft.util';
import { SequenceForm, SequenceStart } from './sequence-form';
import { SequenceViewComponent } from './sequence-view.component';
import { SequenceRefusal, placeSequenceRefusal } from './sequence-words';

/**
 * A new render of an Unreal project's level sequence. The address may name an
 * earlier version and one of its shots (`?version=<id>&shot=<name>`): that shot
 * is then rendered again.
 */
@Component({
  selector: 'app-sequence-page',
  standalone: true,
  imports: [MatProgressSpinnerModule, SequenceViewComponent],
  template: `
    @if (!assets().length) {
      <p>This project has no Unreal project file yet, so nothing can be rendered.</p>
    } @else if (model(); as model) {
      <app-sequence-view [model]="model" [assets]="assets()" [preselect]="preselect" [autoRead]="autoRead"
        [refusal]="refusal()" [submitting]="submitting()" (start)="start()" (cancelled)="cancel()" />
    } @else {
      <mat-spinner diameter="40" aria-label="The page is being read" />
    }
  `,
})
export class SequencePageComponent implements OnInit {
  private readonly sequences = inject(SequenceService);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly snackBar = inject(MatSnackBar);
  private readonly auth = inject(AuthService);
  private readonly element = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  readonly project = input.required<Project>();
  readonly assets = input.required<Asset[]>();

  protected readonly model = signal<SequenceForm | null>(null);
  protected readonly refusal = signal<SequenceRefusal | null>(null);
  protected readonly submitting = signal(false);
  protected preselect: string[] | null = null;
  protected autoRead = false;
  private from = '';
  private started = false;

  ngOnInit(): void {
    if (!this.assets().length) return;
    const query = this.route.snapshot.queryParamMap;
    const version = Number(query.get('version')) || null;
    const shot = query.get('shot');
    this.from = version ? `${version}/${shot}` : '';
    const kept = takeKept(this.project().id, this.from, this.auth.user?.username);
    if (kept) {
      this.open({}, kept.values['selection'] === 'shots' ? kept.shots : null, kept.values);
      return;
    }
    const earlier: Observable<SequenceStart | null> = version ? this.sequences.get(version).pipe(
      map(found => ({ asset: found.asset, map: found.map, sequence: found.sequence, preset: found.preset })),
      catchError(() => of(null)),
    ) : of(null);
    earlier.subscribe(found => {
      if (found) this.open(found, shot ? [shot] : null);
      else this.lastOfProject().subscribe(start => {
        this.open(start, null);
        if (version) this.unreadable();
      });
    });
  }

  protected start(): void {
    const model = this.model();
    if (!model?.canSubmit() || this.submitting()) return;
    this.submitting.set(true);
    this.refusal.set(null);
    this.sequences.create(model.payload()).subscribe({
      next: created => {
        this.started = true;
        this.snackBar.open(`Started "${created.name}"`, 'Dismiss', { duration: 3000 });
        void this.router.navigate(['/projects', this.project().id], { replaceUrl: true });
      },
      error: (error: unknown) => {
        this.submitting.set(false);
        this.refusal.set(placeSequenceRefusal(model, error));
        // The start button is at the bottom and lost the focus: go to what says why.
        afterNextRender(() => {
          const page = this.element.nativeElement;
          (page.querySelector<HTMLElement>('.mat-form-field-invalid input')
            ?? page.querySelector<HTMLElement>('.refusal'))?.focus();
        }, { injector: this.injector });
      },
    });
  }

  protected cancel(): void { void this.router.navigate(['/projects', this.project().id]); }

  /** A reload keeps what was entered. */
  @HostListener('window:pagehide')
  keep(): void {
    const model = this.model();
    const user = this.auth.user?.username;
    if (model && user && !this.started) {
      // While shots are still being read, the ticks are not there yet: keep what they will be.
      const shots = model.discovery?.status === 'DONE' ? model.shots : model.ticksBefore ?? this.preselect ?? [];
      keep(this.project().id, { user, from: this.from, values: model.form.getRawValue(), shots });
    }
  }

  /** A "new version" of a version that cannot be read: no frames are chosen for the user. */
  private unreadable(): void {
    this.model()!.form.controls.selection.setValue('');
    this.refusal.set({
      group: 'what',
      message: 'The earlier version could not be read, so its shot is not chosen. Check what to render.',
    });
  }

  /** FR-SU-2: map, sequence and preset from the project's last render, else its last reading of shots. */
  private lastOfProject(): Observable<SequenceStart> {
    const id = this.project().id;
    const paths = (found?: SequenceStart): SequenceStart =>
      found ? { map: found.map, sequence: found.sequence, preset: found.preset } : {};
    return this.sequences.list(id).pipe(
      switchMap(versions => versions.length
        ? of(versions) : this.sequences.listDiscoveries(id)),
      map(found => paths(found[0])),
      catchError(() => of({})),
    );
  }

  private open(start: SequenceStart, shots: string[] | null, values?: Record<string, unknown>): void {
    const first = this.assets()[0].id;
    const asset = this.assets().some(a => a.id === start.asset) ? start.asset : first;
    const model = new SequenceForm({ ...start, asset, sound: this.project().unreal_sound ?? false });
    if (values) model.form.patchValue(values);
    model.form.valueChanges.subscribe(() => this.refusal.set(null));
    if (shots) {
      model.form.controls.selection.setValue('shots');
      this.preselect = shots;
      this.autoRead = true;
    }
    this.model.set(model);
  }
}

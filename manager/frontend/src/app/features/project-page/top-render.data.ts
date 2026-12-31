// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { DestroyRef, Injectable, Signal, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { Observable, combineLatest } from 'rxjs';
import { Animation, AnimationService } from '../../core/services/animation.service';
import { Job, JobService } from '../../core/services/job.service';
import { ProjectRender, ProjectRendersService, RenderPictures } from '../../core/services/project-renders.service';
import { SequenceService } from '../../core/services/sequence.service';
import { SequenceSubmission } from '../../core/services/sequence.types';
import { TiledJob, TiledJobService } from '../../core/services/tiled-job.service';
import { askWhenMoved } from './ask-when-moved.util';
import { STRIP_PLACES } from './strip.util';

/** What the settings of a Blender render are read from. */
export type BlenderRecord = Job | TiledJob | Animation;

/**
 * What the page shows of the render on top besides the list: its pictures, and the record behind it.
 * Each is asked for again only when the render has moved on, and after an answer that failed.
 */
@Injectable()
export class TopRenderData {
  private readonly renders = inject(ProjectRendersService);
  private readonly animations = inject(AnimationService);
  private readonly tiled = inject(TiledJobService);
  private readonly jobs = inject(JobService);
  private readonly sequences = inject(SequenceService);
  private readonly destroyed = inject(DestroyRef);

  readonly pictures = signal<RenderPictures | null>(null);
  readonly version = signal<SequenceSubmission | null>(null);
  readonly record = signal<BlenderRecord | null>(null);
  readonly animation = computed(() => {
    const record = this.record();
    return record && 'frames' in record ? record : null;
  });
  /** Only a single render's record is one job. */
  readonly job = computed(() => {
    const record = this.record();
    return record && 'assigned_worker' in record ? record : null;
  });

  /** A panel that shows the settings or videos is open. */
  readonly wantsRecord = signal(false);
  /** The shots are shown: they are read at every refresh while something still happens. */
  readonly wantsShots = signal(false);
  /** Part of what the record is asked for with, so that another number asks again. */
  private round = 0;
  private asked = 0;

  /** Call once, in the constructor of the component that shows the render. */
  connect(render: Signal<ProjectRender>, projectId: Signal<string>): void {
    const moved = ({ kind, id, state, done, failed, videos }: ProjectRender): string =>
      [kind, id, state, done, failed, videos, this.round].join();
    this.follow(render, one => one.done || one.kind === 'sequence' ? [one.done, one.thumbnail].join() : null,
      one => this.renders.pictures(projectId(), one, STRIP_PLACES), this.pictures);
    this.follow(render, one => {
      if (one.kind !== 'sequence') return null;
      const over = one.state === 'done' || one.state === 'failed' || one.state === 'canceled';
      return this.wantsShots() && !over ? `${++this.asked}` : moved(one);
    }, one => this.sequences.get(Number(one.id)), this.version);
    // The record of a single render says on which machine and card it renders, and where it failed before: each
    // new try has another start.
    this.follow(render, one => one.kind === 'single' ? [moved(one), one.started_at, one.machines].join()
      : this.wantsRecord() && one.kind !== 'sequence' ? moved(one) : null,
      one => this.recordOf(one)!, this.record);
  }

  /** Something was done to a part of the render that the list may not show: the next refresh reads the record again. */
  invalidate(): void { this.round++; }

  recordOf({ kind, id }: ProjectRender): Observable<BlenderRecord> | null {
    switch (kind) {
      case 'animation': return this.animations.get(Number(id));
      case 'tiled': return this.tiled.get(id);
      case 'single': return this.jobs.get(Number(id));
      case 'sequence': return null;
    }
  }

  /** Asks again when `key` has changed since the last good answer; null asks for nothing. */
  private follow<T>(
    render: Signal<ProjectRender>, key: (render: ProjectRender) => string | null,
    ask: (render: ProjectRender) => Observable<T>, target: { set(value: T): void },
  ): void {
    const wants = toObservable(computed(() => `${this.wantsRecord()}${this.wantsShots()}`));
    askWhenMoved(combineLatest([toObservable(render), wants]), ([one]) => key(one), ([one]) => ask(one))
      .pipe(takeUntilDestroyed(this.destroyed)).subscribe(answer => target.set(answer));
  }
}

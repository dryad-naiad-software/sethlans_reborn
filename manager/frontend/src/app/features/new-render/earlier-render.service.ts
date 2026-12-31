// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injectable, inject } from '@angular/core';
import { Observable, catchError, map, of } from 'rxjs';
import { AnimationService } from '../../core/services/animation.service';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { prefillOf } from '../project-page/render-again.util';
import { JobPrefillData } from '../projects/job-create-form.types';
import { BlenderRecord } from '../project-page/top-render.data';

/** The text an address carries to start from an earlier render: `animation-12`, `tiled-<id>`, `single-7`. */
export function earlierKey(record: BlenderRecord): string {
  if ('tile_count_x' in record) return `tiled-${record.id}`;
  return `${'frame_step' in record ? 'animation' : 'single'}-${record.id}`;
}

/** The settings of the earlier render a "render again" starts from. */
@Injectable({ providedIn: 'root' })
export class EarlierRender {
  private readonly animations = inject(AnimationService);
  private readonly tiled = inject(TiledJobService);
  private readonly jobs = inject(JobService);

  /** `undefined` without one, or when it can no longer be read. */
  prefill(key: string): Observable<JobPrefillData | undefined> {
    const match = /^(animation|tiled|single)-([0-9a-f-]+)$/i.exec(key);
    if (!match) return of(undefined);
    const [, kind, id] = match;
    const record: Observable<BlenderRecord> = kind === 'animation' ? this.animations.get(Number(id))
      : kind === 'tiled' ? this.tiled.get(id) : this.jobs.get(Number(id));
    return record.pipe(map(prefillOf), catchError(() => of(undefined)));
  }
}

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, DestroyRef, inject, input, output, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AssetService } from '../../core/services/asset.service';
import { AuthService } from '../../core/services/auth.service';
import { serverErrorText } from '../../core/services/server-error-text.util';
import { CardHold } from '../../core/services/unreal-measurement.model';

/** An uploaded version of an Unreal project that waits because it stopped graphics cards; an admin lets it go on (#785). */
@Component({
  selector: 'app-card-hold-notice',
  standalone: true,
  imports: [MatButtonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="text" role="status">
      <strong>{{ hold().name }}</strong>
      <p>{{ hold().reason }}</p>
    </div>
    @if (auth.isAdmin) {
      <button mat-stroked-button type="button" [attr.aria-label]="'Let ' + hold().name + ' go on'" [disabled]="busy()"
        (click)="release()">Let it go on</button>
    }
  `,
  styles: [`
    :host {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 16px;
      margin-bottom: 20px; padding: 12px 16px; border: 1px solid var(--hold); border-radius: 8px; background: var(--card);
    }
    .text { flex: 1 1 300px; min-width: 0; overflow-wrap: anywhere; }
    p { margin: 2px 0 0; }
    button { flex: none; }
  `],
})
export class CardHoldNoticeComponent {
  private readonly assets = inject(AssetService);
  private readonly snackBar = inject(MatSnackBar);
  private readonly destroyRef = inject(DestroyRef);
  protected readonly auth = inject(AuthService);

  readonly hold = input.required<CardHold>();
  /** The page reads the project again; also after a refusal, for example when another admin was faster. */
  readonly changed = output<void>();
  protected readonly busy = signal(false);

  protected release(): void {
    this.busy.set(true);
    this.assets.releaseHold(this.hold().asset_id).pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: ({ detail }) => this.done(detail, 15000),
      error: (error: unknown) => this.done(serverErrorText(error, 'That did not work. Try again.'), 5000),
    });
  }

  private done(text: string, duration: number): void {
    this.busy.set(false);
    this.snackBar.open(text, 'Dismiss', { duration });
    this.changed.emit();
  }
}

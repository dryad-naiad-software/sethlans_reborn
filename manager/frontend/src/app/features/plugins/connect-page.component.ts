// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, OnDestroy, inject } from '@angular/core';
import { ActivatedRoute } from '@angular/router';
import { Subscription, interval } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AuthService } from '../../core/services/auth.service';
import { refusalDetail } from '../../core/services/refusal-text.util';
import {
  BlenderClientService, ClientKind, ClientToken, PairingCode,
} from '../../core/services/blender-client.service';
import { ConnectedComputersComponent } from './connected-computers.component';
import {
  CLIENT_KIND_TEXT, PAIRING_CODE_LIFETIME_MS, fingerprintLines,
  formatCountdown, isClientKind, tokensNewerThan,
} from './plugins-text.util';

/**
 * The Connect page of one client kind (route data `clientKind`; `/connect-blender`, `/connect-unreal`):
 * a pairing code with its countdown, the manager address and the
 * certificate fingerprint, and the connected computers of that kind.
 */
@Component({
  selector: 'app-connect-page',
  standalone: true,
  imports: [MatButtonModule, MatIconModule, ConnectedComputersComponent],
  template: `
    <h1>Connect {{ label }}</h1>
    @if (!allowed) {
      <p class="unreal-off">Unreal is not turned on for your account; ask an administrator.</p>
    } @else {
      <p>Get a code, then enter it with this manager's address in {{ label }}.</p>

      <button mat-raised-button color="primary" class="get-code"
              [disabled]="requesting" (click)="getCode()">
        <mat-icon>key</mat-icon>
        {{ code || expired ? 'Get a new code' : 'Get a code' }}
      </button>

      @if (code) {
        <div class="pairing panel padded">
          <div class="code">{{ code.code }}</div>
          <p class="countdown">Expires in {{ countdown }}</p>
          <p>Manager address: <code class="origin">{{ origin }}</code></p>
          <p>Certificate fingerprint:</p>
          <div class="fingerprint">
            @for (line of fingerprint; track $index) {
              <div>{{ line }}</div>
            }
          </div>
          <p>{{ label }} shows this fingerprint too. Connect only if they match.</p>
        </div>
      } @else if (expired) {
        <p class="expired">The code expired.</p>
      }

      @for (name of connectedNames; track $index) {
        <p class="connected">Connected: {{ name }}</p>
      }

      <h2>Connected computers</h2>
      <app-connected-computers [clientKind]="clientKind" [live]="code !== null"
                               (rowsChange)="onRows($event)" />
    }
  `,
  styles: [`
    .get-code { margin: 8px 0 16px; }
    .pairing { max-width: 820px; box-sizing: border-box; margin-bottom: 16px; }
    .code { font-family: Consolas, 'Courier New', monospace; font-size: 40px; font-weight: 600; letter-spacing: 4px; margin: 8px 0; }
    .fingerprint { font-family: Consolas, 'Courier New', monospace; font-size: 15px; line-height: 1.5; margin-bottom: 8px; }
    .expired { color: var(--bad); }
    .connected { color: var(--go); font-weight: 600; }
  `],
})
export class ConnectPageComponent implements OnDestroy {
  private readonly service = inject(BlenderClientService);
  private readonly snackBar = inject(MatSnackBar);
  private readonly auth = inject(AuthService);

  /** An Unreal code needs the Unreal tick (UR-WEB-6); read live. */
  get allowed(): boolean { return this.clientKind !== 'unreal' || this.auth.canSendUnreal; }

  readonly clientKind: ClientKind;
  readonly label: string;
  readonly origin = window.location.origin;

  code: PairingCode | null = null;
  fingerprint: string[] = [];
  countdown = '';
  expired = false;
  requesting = false;
  /** The logged-in user's computers that paired after the shown code was made. */
  connectedNames: string[] = [];

  /** Local deadline (browser clock, set when the code arrives), so a clock that is off cannot skew the countdown. */
  private deadlineMs = 0;
  /** When the manager made the code, on the server's clock (`expires_at` minus the code's life). */
  private codeMadeAtMs = 0;
  private tickSub?: Subscription;
  private createSub?: Subscription;

  constructor() {
    const kind: unknown = inject(ActivatedRoute).snapshot.data['clientKind'];
    if (!isClientKind(kind)) {
      throw new Error(`Connect page: unknown client kind ${JSON.stringify(kind)} in the route data`);
    }
    this.clientKind = kind;
    this.label = CLIENT_KIND_TEXT[kind].label;
  }

  ngOnDestroy(): void {
    this.tickSub?.unsubscribe();
    this.createSub?.unsubscribe();
  }

  /** Make a code; a new one replaces the shown one (the manager voids the old one). */
  getCode(): void {
    this.requesting = true;
    this.createSub?.unsubscribe();
    this.createSub = this.service.createCode(this.clientKind).subscribe({
      next: code => {
        this.requesting = false;
        this.showCode(code);
      },
      error: (err: unknown) => {
        this.requesting = false;
        this.snackBar.open(refusalDetail(err) ?? 'Failed to make a code', 'Dismiss', { duration: 5000 });
      },
    });
  }

  /**
   * The table's rows: name the logged-in user's computers that paired after
   * the code was made (server times on both sides), so two admins pairing at
   * once do not see each other's computer.
   */
  onRows(rows: ClientToken[]): void {
    if (this.code === null) return;
    const username = this.auth.user?.username;
    this.connectedNames = tokensNewerThan(rows, this.codeMadeAtMs)
      .filter(row => row.username === username)
      .map(row => row.name);
  }

  private showCode(code: PairingCode): void {
    this.code = code;
    this.expired = false;
    this.connectedNames = [];
    this.fingerprint = fingerprintLines(code.cert_fingerprint);
    this.deadlineMs = Date.now() + PAIRING_CODE_LIFETIME_MS;
    this.codeMadeAtMs = Date.parse(code.expires_at) - PAIRING_CODE_LIFETIME_MS;
    this.tickSub?.unsubscribe();
    this.tick();
    this.tickSub = interval(1000).subscribe(() => this.tick());
  }

  private tick(): void {
    const remainingMs = this.deadlineMs - Date.now();
    if (remainingMs <= 0) {
      this.expire();
      return;
    }
    this.countdown = formatCountdown(remainingMs);
  }

  /** At expiry the code is hidden, the countdown and the table's reload stop. */
  private expire(): void {
    this.tickSub?.unsubscribe();
    this.tickSub = undefined;
    this.code = null;
    this.fingerprint = [];
    this.countdown = '';
    this.expired = true;
  }
}

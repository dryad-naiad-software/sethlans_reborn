// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Clipboard } from '@angular/cdk/clipboard';
import { Component, ElementRef, afterNextRender, computed, inject, input, output, signal, viewChild } from '@angular/core';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { ErrorStateMatcher } from '@angular/material/core';
import { MatDialogModule } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { PhoneSetUp } from '../../core/services/second-step.service';
import { ViewportService } from '../../core/services/viewport.service';
import { StepRefusal } from './phone-code-text.util';
import { QrPictureComponent } from './qr-picture.component';
import { selectField, selectRefused } from './step-field.util';

/**
 * The secret goes into the phone, and the phone's first code comes back. Nobody can scan their own screen,
 * so on a phone the link to the app and the key come first and the picture waits behind a link.
 */
@Component({
  selector: 'app-scan-step',
  standalone: true,
  imports: [
    ReactiveFormsModule, MatButtonModule, MatDialogModule, MatFormFieldModule, MatIconModule, MatInputModule, QrPictureComponent,
  ],
  template: `
    <form (submit)="submit($event)">
      <h2 mat-dialog-title #heading tabindex="-1">{{ title() }}</h2>
      <mat-dialog-content>
        <p class="step">Step 2 of 3</p>
        @if (phone()) {
          <a mat-stroked-button class="open-app" [href]="setUp().uri">Open in the authenticator app</a>
        } @else {
          <p><strong>Scan this with an authenticator app</strong></p>
        }
        <div class="ways">
          @if (!phone()) { <app-qr-picture [rows]="setUp().qr" /> }
          <div>
            <div class="dim">{{ phone() ? 'Or copy this key into the app:' : 'Or type this key:' }}</div>
            <div class="key">
              @for (line of keyLines(); track $index) { <div>{{ line }}</div> }
            </div>
            <button mat-stroked-button type="button" class="copy" (click)="copy()"><mat-icon>content_copy</mat-icon>Copy</button>
            <span class="said" role="status">{{ said() }}</span>
          </div>
        </div>
        @if (phone()) {
          <p>
            <button type="button" class="link show-picture" [attr.aria-expanded]="picture()" (click)="picture.set(!picture())">
              Show the picture for another phone
            </button>
          </p>
          @if (picture()) { <app-qr-picture [rows]="setUp().qr" /> }
        }
        <mat-form-field subscriptSizing="dynamic">
          <mat-label>6-digit code from the app</mat-label>
          <input matInput #field class="code" [formControl]="code" autocomplete="one-time-code" inputmode="numeric"
                 [readonly]="busy()" [errorStateMatcher]="wrong" aria-describedby="scan-refusal" />
        </mat-form-field>
        <div id="scan-refusal" aria-live="polite">
          @if (refusal(); as refusal) { <p class="error">{{ refusal.text }}</p> }
        </div>
      </mat-dialog-content>
      <mat-dialog-actions align="end">
        <button mat-button type="button" mat-dialog-close [disabled]="busy()">Cancel</button>
        <button mat-raised-button color="primary" type="submit" class="go" disabledInteractive [disabled]="busy()">Turn on</button>
      </mat-dialog-actions>
    </form>
  `,
  styles: [`
    :host, form { display: contents; }
    .open-app { width: 100%; margin-bottom: 16px; }
    .ways { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 20px; margin: 4px 0 18px; }
    .dim { color: var(--dim); }
    .key { margin: 2px 0 8px; font-size: 16px; font-weight: 600; letter-spacing: .03em; font-variant-numeric: tabular-nums; }
    .link { padding: 0; border: 0; background: none; color: var(--run); font: inherit; text-decoration: underline; cursor: pointer; }
    app-qr-picture + mat-form-field { margin-top: 16px; }
  `],
})
export class ScanStepComponent {
  readonly title = input.required<string>();
  readonly setUp = input.required<PhoneSetUp>();
  readonly busy = input.required<boolean>();
  readonly refusal = input.required<StepRefusal | null>();
  readonly typed = output<string>();

  protected readonly phone = inject(ViewportService).phone;
  /** The picture on a phone, for somebody whose authenticator app is on another one. */
  protected readonly picture = signal(false);
  protected readonly said = signal('');
  protected readonly code = new FormControl('', { nonNullable: true });
  protected readonly wrong: ErrorStateMatcher = { isErrorState: () => this.refusal()?.field === 'code' };
  /** Groups of four, half of them in each line. */
  protected readonly keyLines = computed(() => {
    const groups = this.setUp().key.split(' ');
    const half = Math.ceil(groups.length / 2);
    return [groups.slice(0, half).join(' '), groups.slice(half).join(' ')];
  });

  private readonly clipboard = inject(Clipboard);
  private readonly field = viewChild.required<ElementRef<HTMLInputElement>>('field');
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');

  constructor() {
    // On a phone the keyboard would cover the link to the app.
    afterNextRender(() => (this.phone() ? this.heading() : this.field()).nativeElement.focus());
    selectRefused(this.refusal, () => this.field().nativeElement);
  }

  protected copy(): void {
    const copied = this.clipboard.copy(this.setUp().key.replaceAll(' ', ''));
    this.said.set(copied ? 'Copied.' : 'Could not copy; select the key and copy it by hand.');
  }

  protected submit(event: Event): void {
    event.preventDefault();
    if (this.busy()) return;
    if (this.code.value.trim()) this.typed.emit(this.code.value);
    else selectField(this.field().nativeElement);
  }
}

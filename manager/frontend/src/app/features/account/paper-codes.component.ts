// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Clipboard } from '@angular/cdk/clipboard';
import { DOCUMENT } from '@angular/common';
import { Component, ElementRef, afterNextRender, inject, input, model, output, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatDialogModule } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { ViewportService } from '../../core/services/viewport.service';
import { saveText } from '../../shared/log-file.util';
import { PhoneCodeTask } from './phone-code-text.util';

/** The paper codes, shown this one time; done only once the person says they are saved. Printing: `_phone-code.scss`. */
@Component({
  selector: 'app-paper-codes',
  standalone: true,
  imports: [FormsModule, MatButtonModule, MatCheckboxModule, MatDialogModule, MatIconModule],
  template: `
    <h2 mat-dialog-title #heading tabindex="-1">Your paper codes</h2>
    <mat-dialog-content>
      @if (task() !== 'newPaperCodes') {
        <p class="step">Step 3 of 3</p>
        <p class="done-text">
          <span class="is-on">The phone code is on.</span> You were signed out on your other computers. Connected editors stay connected.
          @if (task() === 'newPhone') { Your old paper codes no longer work. }
        </p>
      }
      <p>Each paper code signs you in once when your phone is not at hand. They are shown only now.</p>
      <ul class="codes">
        @for (code of codes(); track code) { <li>{{ code }}</li> }
      </ul>
      <div class="buttons">
        <button mat-stroked-button type="button" class="copy" (click)="copy()"><mat-icon>content_copy</mat-icon>Copy</button>
        @if (!phone()) {
          <button mat-stroked-button type="button" class="print" (click)="print()"><mat-icon>print</mat-icon>Print</button>
        }
        <button mat-stroked-button type="button" class="save" (click)="save()"><mat-icon>download</mat-icon>Save as file</button>
        <span class="said" role="status">{{ said() }}</span>
      </div>
      <mat-checkbox [(ngModel)]="saved">I have saved them</mat-checkbox>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-raised-button color="primary" type="button" class="done" [disabled]="!saved()" (click)="done.emit()">Done</button>
    </mat-dialog-actions>
  `,
  styles: [`
    :host { display: contents; }
    .is-on { color: var(--go); font-weight: 600; }
    .codes {
      display: grid; grid-template-columns: 1fr 1fr; gap: 6px 24px; margin: 0 0 16px; padding: 14px 20px;
      border: 1px solid var(--line); border-radius: 8px; background: var(--page); color: var(--ink);
      font: 600 17px/1.5 Consolas, Menlo, 'DejaVu Sans Mono', monospace; list-style: none;
    }
    .buttons { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 9px; }
    /* The box stands under the edge of the buttons; its larger touch area reaches beyond. */
    mat-checkbox { margin-left: -11px; --mat-checkbox-label-text-size: 15px; --mat-checkbox-label-text-tracking: normal; }
    @media (max-width: 599.98px) { .codes { grid-template-columns: 1fr; gap: 1px; padding: 10px 16px; text-align: center; } }
  `],
})
export class PaperCodesComponent {
  readonly codes = input.required<readonly string[]>();
  readonly task = input.required<PhoneCodeTask>();
  readonly saved = model.required<boolean>();
  readonly done = output<void>();

  protected readonly phone = inject(ViewportService).phone;
  protected readonly said = signal('');
  private readonly clipboard = inject(Clipboard);
  private readonly window = inject(DOCUMENT).defaultView;
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');

  constructor() {
    afterNextRender(() => this.heading().nativeElement.focus());
  }

  protected copy(): void {
    this.said.set(this.clipboard.copy(this.lines()) ? 'Copied.' : 'Could not copy; select the codes and copy them by hand.');
  }

  protected print(): void {
    this.window?.print();
  }

  protected save(): void {
    saveText('sethlans-paper-codes.txt', this.lines());
  }

  private lines(): string {
    return this.codes().join('\n') + '\n';
  }
}

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, ElementRef, Injector, afterNextRender, inject, input, output, viewChild } from '@angular/core';
import { Worker } from '../../core/services/worker.service';
import { MachineDetailsComponent } from './machine-details.component';
import { WorkerCardPatch } from './worker-row.util';

/** The part of a machine's card that "Details" opens. */
@Component({
  selector: 'app-details-section',
  standalone: true,
  imports: [MachineDetailsComponent],
  template: `
    <section #section class="details" tabindex="-1" [id]="'details-' + worker().uuid" [hidden]="!open()"
             [attr.aria-label]="'Details of ' + worker().name">
      @if (open()) { <app-machine-details [worker]="worker()" (cardsUpdated)="cardsUpdated.emit($event)" /> }
    </section>
  `,
  styles: [`.details { margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--line); outline: none; }`],
})
export class DetailsSectionComponent {
  private readonly injector = inject(Injector);
  private readonly section = viewChild.required<ElementRef<HTMLElement>>('section');

  readonly worker = input.required<Worker>();
  readonly open = input.required<boolean>();
  readonly cardsUpdated = output<WorkerCardPatch>();

  /** For the line on the card that opened it and is gone now. */
  focusWhenOpen(): void {
    afterNextRender(() => this.section().nativeElement.focus({ preventScroll: true }), { injector: this.injector });
  }
}

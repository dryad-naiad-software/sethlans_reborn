// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, input } from '@angular/core';
import { ReactiveFormsModule } from '@angular/forms';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { PrioritySelectComponent } from '../../shared/priority-select.component';
import { RENDER_DEVICES } from '../projects/render-payload.util';
import { RenderForm } from './render-form';

/** Which hardware renders, and how early in the queue. */
@Component({
  selector: 'app-machines-group',
  standalone: true,
  imports: [ReactiveFormsModule, MatFormFieldModule, MatSelectModule, PrioritySelectComponent],
  template: `
    <form class="field-row" [formGroup]="model().form" (submit)="$event.preventDefault()">
      <mat-form-field><mat-label>Device</mat-label>
        <mat-select formControlName="renderDevice">
          @for (d of devices; track d.value) { <mat-option [value]="d.value">{{ d.label }}</mat-option> }
        </mat-select></mat-form-field>
      <app-priority-select [control]="model().form.controls.priority" />
    </form>
  `,
})
export class MachinesGroupComponent {
  readonly model = input.required<RenderForm>();
  readonly devices = RENDER_DEVICES;
}

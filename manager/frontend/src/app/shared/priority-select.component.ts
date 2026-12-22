// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, Input, inject } from '@angular/core';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { AuthService } from '../core/services/auth.service';
import { JobPriority, priorityOptionsFor } from '../core/services/priority.util';

/** One select for a job priority: Low, Normal, High, Urgent (a person: Low, Normal); Normal unless the control says otherwise. */
@Component({
  selector: 'app-priority-select',
  standalone: true,
  imports: [ReactiveFormsModule, MatFormFieldModule, MatSelectModule],
  template: `
    <mat-form-field class="priority-select">
      <mat-label>Priority</mat-label>
      <mat-select [formControl]="control">
        @for (o of options; track o.value) {
          <mat-option [value]="o.value">{{ o.label }}</mat-option>
        }
      </mat-select>
    </mat-form-field>
  `,
  styles: [`:host { display: block; } .priority-select { width: 100%; }`],
})
export class PrioritySelectComponent {
  @Input({ required: true }) control!: FormControl<JobPriority>;
  private readonly auth = inject(AuthService);

  /** Read live: an admin sees four choices, a person Low and Normal (UR-WEB-6). */
  get options() { return priorityOptionsFor(this.auth.isAdmin); }
}

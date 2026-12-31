// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatDialog } from '@angular/material/dialog';
import { SethlansShareService } from '../../core/services/sethlans-share.service';
import { asked } from '../../shared/ask.util';
import { SaveState } from './save-state';
import { SettingFieldComponent } from './setting-field.component';
import { SettingRowComponent } from './setting-row.component';

/** The network folder that holds the Unreal projects. */
@Component({
  selector: 'app-share-setting',
  standalone: true,
  imports: [SettingFieldComponent, SettingRowComponent],
  template: `
    <app-setting-row key="share" title="Shared folder" [wide]="true" [state]="state" [unread]="unread()" (again)="load()"
                     text="Where the machines find the projects: a network address such as \\\\nas.example.lan\\sethlans. Each machine that renders Unreal has the same address in its own settings.">
      @for (warning of warnings(); track warning) { <p more class="warning">{{ warning }}</p> }
      @if (folder() !== null) {
        <app-setting-field #field key="share" class="folder" [value]="folder()!" [busy]="state.saving()" (save)="change($event, field)" />
      }
    </app-setting-row>
  `,
  styles: [`
    .folder { flex: 1; max-width: 560px; }
    .warning { margin: 0; color: var(--hold); font-size: 13px; }
  `],
})
export class ShareSettingComponent implements OnInit {
  private readonly service = inject(SethlansShareService);
  private readonly dialog = inject(MatDialog);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly state = new SaveState();
  /** Null until it is known, '' when none is set. */
  protected readonly folder = signal<string | null>(null);
  protected readonly warnings = signal<readonly string[]>([]);
  protected readonly unread = signal(false);

  ngOnInit(): void { this.load(); }

  protected load(): void {
    this.service.get().pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: answer => { this.unread.set(false); this.folder.set(answer.sethlans_share); },
      error: () => this.unread.set(true),
    });
  }

  protected change(folder: string, field: SettingFieldComponent): void {
    const save = (): void => this.save(folder, field);
    if (!this.folder()) return save();
    asked(this.dialog, folder ? {
      title: 'Change the shared folder?', confirmText: 'Change',
      message: 'Machines that still have the old address get no Unreal renders until you change it on each of them too.',
    } : {
      title: 'Remove the shared folder?', confirmText: 'Remove',
      message: 'Without a shared folder no machine gets Unreal renders.',
    }).subscribe(save);
  }

  private save(folder: string, field: SettingFieldComponent): void {
    this.warnings.set([]);
    this.service.set(folder).pipe(this.state.follow()).subscribe({
      next: answer => {
        this.folder.set(answer.sethlans_share);
        this.warnings.set(answer.warnings ?? []);
        field.done(folder);
      },
      error: () => undefined, // the row says why; the typed text stays
    });
  }
}

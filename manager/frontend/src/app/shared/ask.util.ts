// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { MatDialog } from '@angular/material/dialog';
import { Observable, filter } from 'rxjs';
import { ConfirmDialogComponent, ConfirmDialogData } from './confirm-dialog.component';

/** Asks the question; answers only when it was confirmed. */
export function asked(dialog: MatDialog, data: ConfirmDialogData): Observable<unknown> {
  return dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(filter((sure: unknown) => sure === true));
}

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { CanDeactivateFn } from '@angular/router';
import { Observable } from 'rxjs';

/** Leaving while the scene is being uploaded asks first. */
export const leaveUploadGuard: CanDeactivateFn<{ mayLeave(): boolean | Observable<boolean> }> =
  page => page.mayLeave();

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpErrorResponse } from '@angular/common/http';
import { serverErrorText } from './server-error-text.util';

const refused = (status: number, error: unknown) => new HttpErrorResponse({ status, error });

describe('serverErrorText', () => {
  it('returns the server error text', () => {
    const busy = 'A render of this project is still running; cancel its jobs first.';
    expect(serverErrorText(refused(409, { error: busy }), 'x')).toBe(busy);
  });

  it('returns the fallback when the body has no non-empty error string', () => {
    for (const body of [null, 'text', { detail: 'Not found.' }, { error: '' }, { error: '  ' }, { error: 3 }]) {
      expect(serverErrorText(refused(404, body), 'Failed')).withContext(JSON.stringify(body)).toBe('Failed');
    }
    expect(serverErrorText(new Error('boom'), 'Failed')).toBe('Failed');
  });
});

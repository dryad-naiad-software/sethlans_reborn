// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { fieldErrors, isForbidden, refusalDetail, refusalText } from './refusal-text.util';

const fail = (error: unknown) => ({ status: 409, error });

describe('refusal text (UR-SI-6, UR-WEB-5)', () => {
  it('UR-SI-6: a coded refusal shows its detail sentence', () => {
    expect(refusalText(fail({ code: 'last_admin', detail: 'The last admin cannot go.' }), 'x'))
      .toBe('The last admin cannot go.');
  });

  it('UR-SI-6: field errors read as "Label: text" when there is no detail', () => {
    expect(refusalText(fail({ password: ['Too short.', 'Too common.'] }), 'x')).toBe('Password: Too short. Too common.');
    expect(refusalText(fail({ user_scene_limit_gb: ['Too low.'], other: ['x'] }), 'x'))
      .toBe('Scene limit: Too low. other: x');
  });

  it('UR-SI-6: a body with neither gives the fallback, never a status text', () => {
    expect(refusalText(fail(null), 'It failed.')).toBe('It failed.');
    expect(refusalText(fail('<html>'), 'It failed.')).toBe('It failed.');
    expect(refusalText(fail({ detail: '  ' }), 'It failed.')).toBe('It failed.');
  });

  it('UR-SI-6: only a 403 is left to the interceptor', () => {
    expect(isForbidden({ status: 403 })).toBe(true);
    expect(isForbidden({ status: 409 })).toBe(false);
    expect(isForbidden(null)).toBe(false);
  });

  it('UR-SI-6: refusalDetail and fieldErrors ignore the wrong shapes', () => {
    expect(refusalDetail(fail({ detail: 4 }))).toBeNull();
    expect(fieldErrors(fail({ detail: 'x', name: ['a', 5], other: 'no' }))).toEqual({ name: ['a'] });
  });
});

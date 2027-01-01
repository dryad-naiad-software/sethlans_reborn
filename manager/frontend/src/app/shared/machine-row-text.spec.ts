// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { MachineRow, MachineState } from '../core/services/unreal-measurement.model';
import { machineRowText, machineStateText, megabytesText } from './machine-row-text';
import { machineRow } from './machine-row.fixtures';

/** Per-machine memory test FR-MT-U-4 (and NF-2): the texts of one machine row. */

describe('megabytesText', () => {
  it('adds thousands separators', () => {
    expect(megabytesText(20464)).toBe('20,464');
    expect(megabytesText(1234567)).toBe('1,234,567');
  });

  it('leaves small values without a separator', () => {
    expect(megabytesText(999)).toBe('999');
    expect(megabytesText(0)).toBe('0');
  });

  it('shows no fraction digits', () => {
    expect(megabytesText(13689.4)).toBe('13,689');
  });

  it('says "unknown" for a missing or non-finite size', () => {
    expect(megabytesText(null)).toBe('unknown');
    expect(megabytesText(undefined)).toBe('unknown');
    expect(megabytesText(Number.NaN)).toBe('unknown');
    expect(megabytesText(Number.POSITIVE_INFINITY)).toBe('unknown');
    expect(megabytesText('20464' as unknown as number)).toBe('unknown');
  });
});

describe('machineStateText', () => {
  it('shows a fit with the peak and the card size', () => {
    expect(machineStateText(machineRow())).toBe('fits: 13,689 of 20,464 MB');
  });

  it('shows a misfit with the lower bound and the card size', () => {
    const row = machineRow({ state: 'does_not_fit', peak_mb: null, lower_bound_mb: 19012 });
    expect(machineStateText(row)).toBe('does not fit: at least 19,012 MB on a 20,464 MB card');
  });

  it('shows "testing"', () => {
    expect(machineStateText(machineRow({ state: 'testing', peak_mb: null }))).toBe('testing');
  });

  it('shows a failed test with its reason', () => {
    const row = machineRow({ state: 'failed', peak_mb: null, reason: 'Unreal exited with code 3' });
    expect(machineStateText(row)).toBe('test failed: Unreal exited with code 3');
  });

  it('says "no reason given" for a failed test without a reason', () => {
    expect(machineStateText(machineRow({ state: 'failed', reason: null }))).toBe('test failed: no reason given');
    expect(machineStateText(machineRow({ state: 'failed', reason: '' }))).toBe('test failed: no reason given');
  });

  it('shows a re-test due after a driver change', () => {
    expect(machineStateText(machineRow({ state: 'retest_due', stale_reason: 'driver_changed' })))
      .toBe('re-test due (driver changed)');
  });

  it('names the other stale reasons and a stale reference (UP-11)', () => {
    const text = (o: Partial<MachineRow>) => machineStateText(machineRow({ state: 'retest_due', ...o }));
    expect(text({ stale_reason: 'no_spill_check' })).toBe('re-test due (spill could not be checked)');
    expect(text({ stale_reason: 'job_failed' })).toBe('re-test due (a render failed)');
    expect(text({ stale_reason: '', reference_name: 'render-02' })).toBe("re-test due (render-02's test no longer valid)");
    expect(text({ stale_reason: 'other_new' })).toBe('re-test due');
    expect(text({ stale_reason: '' })).toBe('re-test due');
  });

  it('labels the row with the worker name, else the hostname (UP-11)', () => {
    expect(machineRowText(machineRow({ name: 'Studio A' }))).toContain('Studio A, ');
    expect(machineRowText(machineRow({ name: '' }))).toContain('render-01, ');
  });

  it('shows "not tried yet"', () => {
    expect(machineStateText(machineRow({ state: 'not_tried', peak_mb: null }))).toBe('not tried yet');
  });

  it('names the reference machine of a derived fit (UP-11)', () => {
    expect(machineStateText(machineRow({ reference_name: 'render-02' }))).toBe("fits (from render-02's test)");
  });

  it('names the machine a not-tried pair waits for (UP-11)', () => {
    const row = machineRow({ state: 'not_tried', peak_mb: null, waiting_for: 'render-02' });
    expect(machineStateText(row)).toBe("not tried yet (waiting for render-02's test)");
  });

  it('says "unknown" for missing figures instead of hiding them (NF-2)', () => {
    expect(machineStateText(machineRow({ peak_mb: null, card_total_mb: null }))).toBe('fits: unknown of unknown MB');
    const misfit = machineRow({ state: 'does_not_fit', lower_bound_mb: null, card_total_mb: null });
    expect(machineStateText(misfit)).toBe('does not fit: at least unknown MB on a unknown MB card');
  });

  it('shows an unknown state as such, never as another state', () => {
    const row = machineRow({ state: 'measuring' as unknown as MachineState });
    expect(machineStateText(row)).toBe('unknown state: measuring');
    expect(machineStateText(machineRow({ state: null as unknown as MachineState }))).toBe('unknown state: null');
  });
});

/** #841: a result says when its test did not see every shot. */
describe('machineRowText of a test that did not see every shot (#841)', () => {
  const SAMPLED: Partial<MachineRow> = { shots_total: 800, shots_tested: 256 };
  const cases: [string, Partial<MachineRow>, string][] = [
    ['its own test', {}, 'fits: 13,689 of 20,464 MB, 256 of 800 shots tested'],
    ['a result with texture streaming', { with_streaming: true },
      'fits with texture streaming on: 13,689 of 20,464 MB, 256 of 800 shots tested'],
    ["another machine's test", { reference_name: 'render-02' },
      "fits (from render-02's test), 256 of 800 shots tested"],
    ['does not fit: one shot is enough', { state: 'does_not_fit', lower_bound_mb: 19012 },
      'does not fit: at least 19,012 MB on a 20,464 MB card'],
  ];
  for (const [name, overrides, text] of cases) {
    it(name, () => {
      expect(machineStateText(machineRow({ ...SAMPLED, ...overrides }))).toBe(text);
    });
  }

  it('adds nothing when every shot was tested or the numbers are not known', () => {
    const plain = 'fits: 13,689 of 20,464 MB';
    expect(machineStateText(machineRow({ shots_total: 20, shots_tested: 20 }))).toBe(plain);
    expect(machineStateText(machineRow({ shots_total: null, shots_tested: null }))).toBe(plain);
  });
});

/** #732: the second memory test, with texture streaming on, after one that did not fit. */
describe('machineRowText of a second test with texture streaming on (#732)', () => {
  const RESERVED: Partial<MachineRow> = { state: 'does_not_fit', lower_bound_mb: 20900, streaming_reserve_mb: 512 };
  const cases: [string, Partial<MachineRow>, string, string?][] = [
    ['due', { state: 'retest_due', stale_reason: 'try_streaming' },
      'did not fit; testing again with texture streaming on',
      'did not fit; will test again with texture streaming on'],
    ['running', { state: 'testing', with_streaming: true }, 'testing with texture streaming on'],
    ['fits', { state: 'fits', with_streaming: true }, 'fits with texture streaming on: 13,689 of 20,464 MB'],
    ['does not fit', { state: 'does_not_fit', with_streaming: true, lower_bound_mb: 21012 },
      'does not fit, also with texture streaming on: at least 21,012 MB on a 20,464 MB card'],
    ['does not fit only because of the reserve', { ...RESERVED, with_streaming: true },
      'does not fit, also with texture streaming on: needs about 20,900 MB, including a 512 MB reserve, '
      + 'on a 20,464 MB card'],
  ];
  for (const [name, overrides, online, offline] of cases) {
    it(`${name}: online and offline`, () => {
      const start = 'render-01, Radeon RX 7900 XT: ';
      expect(machineRowText(machineRow({ ...overrides, online: true }))).toBe(`${start}${online}`);
      expect(machineRowText(machineRow({ ...overrides, online: false }))).toBe(`${start}${offline ?? online} (off)`);
    });
  }

  it('uses the reserve the manager sends', () => {
    const row = machineRow({ ...RESERVED, with_streaming: true, streaming_reserve_mb: 1024 });
    expect(machineStateText(row)).toContain('including a 1,024 MB reserve');
  });

  it('never names streaming for a row whose test ran without it', () => {
    const plain: [Partial<MachineRow>, string][] = [
      [{ state: 'fits' }, 'fits: 13,689 of 20,464 MB'],
      [{ state: 'testing' }, 'testing'],
      [{ state: 'does_not_fit', lower_bound_mb: 19012 }, 'does not fit: at least 19,012 MB on a 20,464 MB card'],
    ];
    for (const [overrides, state] of plain) {
      expect(machineStateText(machineRow({ ...overrides, with_streaming: false }))).toBe(state);
    }
  });
});

describe('machineRowText', () => {
  it('joins hostname, card name and state', () => {
    expect(machineRowText(machineRow())).toBe('render-01, Radeon RX 7900 XT: fits: 13,689 of 20,464 MB');
  });

  it('adds "(off)" when the machine is offline', () => {
    expect(machineRowText(machineRow({ online: false })))
      .toBe('render-01, Radeon RX 7900 XT: fits: 13,689 of 20,464 MB (off)');
  });

  it('adds no "(off)" while the machine is online', () => {
    expect(machineRowText(machineRow({ online: true }))).not.toContain('(off)');
  });

  it('uses the card kind when the card name is missing', () => {
    expect(machineRowText(machineRow({ card_name: null, state: 'not_tried' })))
      .toBe('render-01, 1002:744c:c8: not tried yet');
    expect(machineRowText(machineRow({ card_name: '', state: 'testing' })))
      .toBe('render-01, 1002:744c:c8: testing');
  });

  it('keeps every state text in the row', () => {
    const cases: [Partial<MachineRow>, string][] = [
      [{ state: 'does_not_fit', lower_bound_mb: 19012 }, 'does not fit: at least 19,012 MB on a 20,464 MB card'],
      [{ state: 'testing' }, 'testing'],
      [{ state: 'failed', reason: 'crash' }, 'test failed: crash'],
      [{ state: 'retest_due', stale_reason: 'driver_changed' }, 're-test due (driver changed)'],
      [{ state: 'not_tried' }, 'not tried yet'],
    ];
    for (const [overrides, state] of cases) {
      expect(machineRowText(machineRow({ ...overrides, online: false })))
        .toBe(`render-01, Radeon RX 7900 XT: ${state} (off)`);
    }
  });
});

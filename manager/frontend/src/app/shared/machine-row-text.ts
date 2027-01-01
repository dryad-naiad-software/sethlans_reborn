// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { MachineRow } from '../core/services/unreal-measurement.model';

const MEGABYTES = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });

/** A size in MB with thousands separators ("20,464"), or "unknown" when missing (NF-2). */
export function megabytesText(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? MEGABYTES.format(value) : 'unknown';
}

const STALE_TEXTS: Record<string, string> = {
  driver_changed: 're-test due (driver changed)',
  no_spill_check: 're-test due (spill could not be checked)',
  job_failed: 're-test due (a render failed)',
};

/** The second memory test with texture streaming on, due after one that did not fit (#732). */
function streamingDueText(row: MachineRow): string {
  return `did not fit; ${row.online ? 'testing' : 'will test'} again with texture streaming on`;
}

function retestDueText(row: MachineRow): string {
  if (row.stale_reason === 'try_streaming') {
    return streamingDueText(row);
  }
  if (STALE_TEXTS[row.stale_reason]) {
    return STALE_TEXTS[row.stale_reason];
  }
  if (!row.stale_reason && row.reference_name) {
    return `re-test due (${row.reference_name}'s test no longer valid)`;
  }
  return 're-test due';
}

/** ", 256 of 800 shots tested" when the test did not see every shot, else "" (#841). */
function untestedShotsText(row: MachineRow): string {
  const { shots_tested: tested, shots_total: total } = row;
  return tested !== null && total !== null && tested < total
    ? `, ${megabytesText(tested)} of ${megabytesText(total)} shots tested`
    : '';
}

function fitsText(row: MachineRow): string {
  if (row.reference_name) {
    return `fits (from ${row.reference_name}'s test)${untestedShotsText(row)}`;
  }
  return `fits${row.with_streaming ? ' with texture streaming on' : ''}: `
    + `${megabytesText(row.peak_mb)} of ${megabytesText(row.card_total_mb)} MB${untestedShotsText(row)}`;
}

/** With a reserve above 0, only that reserve made the test with streaming not fit (#732). */
function doesNotFitText(row: MachineRow): string {
  const need = megabytesText(row.lower_bound_mb);
  const card = `${megabytesText(row.card_total_mb)} MB card`;
  if (!row.with_streaming) {
    return `does not fit: at least ${need} MB on a ${card}`;
  }
  const start = 'does not fit, also with texture streaming on:';
  return row.streaming_reserve_mb > 0
    ? `${start} needs about ${need} MB, including a ${megabytesText(row.streaming_reserve_mb)} MB reserve, on a ${card}`
    : `${start} at least ${need} MB on a ${card}`;
}

/**
 * The memory test state of one machine row (per-machine memory test
 * FR-MT-U-4), e.g. "fits: 13,689 of 20,464 MB". An unknown state is shown
 * as such, never as another state.
 */
export function machineStateText(row: MachineRow): string {
  switch (row.state) {
    case 'fits':
      return fitsText(row);
    case 'does_not_fit':
      return doesNotFitText(row);
    case 'testing':
      return row.with_streaming ? 'testing with texture streaming on' : 'testing';
    case 'failed':
      return `test failed: ${row.reason || 'no reason given'}`;
    case 'retest_due':
      return retestDueText(row);
    case 'not_tried':
      return row.waiting_for ? `not tried yet (waiting for ${row.waiting_for}'s test)` : 'not tried yet';
    default:
      return `unknown state: ${String(row.state)}`;
  }
}

/**
 * The whole row text: "<hostname>, <card name>: <state>", with " (off)"
 * when the machine is offline. The card kind stands in for a missing card name.
 */
export function machineRowText(row: MachineRow): string {
  const card = row.card_name || row.card_kind;
  return `${row.name || row.hostname}, ${card}: ${machineStateText(row)}${row.online ? '' : ' (off)'}`;
}

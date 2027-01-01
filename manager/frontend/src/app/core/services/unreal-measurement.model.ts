// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/**
 * Types of an Unreal project's measurement summary (`unreal_measurement`
 * of `GET /api/projects/{id}/`), of the machine rows (per-machine memory
 * test FR-MT-U-1) and of the pilot's RAM figures, as built by
 * `manager/workers/serializers/unreal_measurement.py`, `machine_rows.py`
 * and `pilot_ram.py` (Unreal render per card FR-PC-MGR-1, -2, -4).
 */

/** One phase's peak private working set and commit, in MB (1..MAX_PEAK_MB). */
export interface UnrealRamPhase {
  ws_mb: number;
  commit_mb: number;
}

/** The warm-up phase, and whether it ran cold. */
export interface UnrealRamWarmup extends UnrealRamPhase {
  cold: boolean;
}

/** A pilot's RAM figures per phase; `warmup` is null when no warm-up ran. */
export interface UnrealRam {
  prep: UnrealRamPhase;
  warmup: UnrealRamWarmup | null;
  render: UnrealRamPhase;
}

/**
 * A memory test state of one (machine, card kind) pair, in the order of the
 * manager's `PAIR_STATES` (`manager/workers/renderers/unreal_machine.py`).
 */
export type MachineState = 'fits' | 'does_not_fit' | 'testing' | 'failed' | 'retest_due' | 'not_tried';

/**
 * One (machine, card kind) row of a measurement key (per-machine memory test
 * FR-MT-U-1, `MachineRowSerializer` in `manager/workers/serializers/machine_rows.py`).
 */
export interface MachineRow {
  /** Null once the worker was deleted. */
  worker: number | null;
  /** The worker's name, the label shown for the machine. */
  name: string;
  hostname: string;
  online: boolean;
  /** `vvvv:dddd:rrrr` (PCI vendor, device, revision or `none`). */
  card_kind: string;
  card_name: string | null;
  card_total_mb: number | null;
  state: MachineState;
  /** The result peak; null until measured. */
  peak_mb: number | null;
  /** `does_not_fit`: the need is at least this many MB. */
  lower_bound_mb: number | null;
  driver_version: string | null;
  /** Why the memory test failed (`failed` only). */
  reason: string | null;
  /** Derived from a covering result of the same machine. */
  covered: boolean;
  /**
   * Why a `retest_due` row is stale ('' when none), e.g. `driver_changed`;
   * `try_streaming`: it did not fit, the next test has texture streaming on (#732).
   */
  stale_reason: string;
  /** The memory test runs, or its result was measured, with texture streaming on (#732). */
  with_streaming: boolean;
  /**
   * `does_not_fit` only because of this reserve, which is part of
   * `lower_bound_mb` (then `with_streaming` is true); else 0.
   */
  streaming_reserve_mb: number;
  /** A result derived from another machine's test: that machine's name. */
  reference_name: string | null;
  /** A not-tried pair held while another machine's test runs: that machine's name. */
  waiting_for: string | null;
  /** Null until measured and for `not_tried`. */
  ram: UnrealRam | null;
  /** The key's shots; null until measured and when it has none (#841). */
  shots_total: number | null;
  /** How many of them the memory test saw; fewer than `shots_total` for a very long sequence. */
  shots_tested: number | null;
}

/** One `unreal_measurement.keys` entry with its machine list. */
export interface UnrealMeasurementKey {
  asset_id: number;
  target_sha256: string;
  engine_build: string;
  map: string;
  sequence: string;
  preset: string;
  machines: MachineRow[];
}

/** An uploaded version whose jobs are not given out because it stopped graphics cards (#785, `CardHoldSerializer`). */
export interface CardHold {
  asset_id: number;
  /** The version's name. */
  name: string;
  since: string;
  /** What happened and what to do; names no machine. */
  reason: string;
}

/** A project's `unreal_measurement`; null for Blender projects. */
export interface UnrealMeasurementSummary {
  held_pending: number;
  held_failed: number;
  held_none: number;
  /** Null in the project list and for worker tokens. */
  keys: UnrealMeasurementKey[] | null;
  /** The newest first; null in the project list. */
  card_holds: CardHold[] | null;
}

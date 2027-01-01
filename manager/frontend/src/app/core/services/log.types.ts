// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** The logs as the manager gives them (#895). */

export type LogLevel = 'DEBUG' | 'INFO' | 'WARNING' | 'ERROR' | 'CRITICAL';

/** One entry of a log; the text of an error with its details holds several lines. */
export interface LogLine {
  /** UTC; null when the entry has no time of its own. */
  at: string | null;
  level: LogLevel | null;
  text: string;
}

/** `waiting`: the machine was asked and has not answered yet. */
export type MachineLogState = 'none' | 'waiting' | 'here' | 'offline' | 'too_old';

/** The last copy of a machine's log, given with every state. */
export interface MachineLog {
  state: MachineLogState;
  requested_at: string | null;
  /** Null, with no lines, when there is no copy. */
  received_at: string | null;
  /** Older lines were left out. */
  cut: boolean;
  lines: LogLine[];
}

export interface MachineLogRequest {
  state: 'waiting';
  requested_at: string;
}

export interface ManagerLog {
  read_at: string;
  cut: boolean;
  lines: LogLine[];
}

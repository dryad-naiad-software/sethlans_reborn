// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** The manager's limit: a failed job is queued again on another machine at most this many times (the server's MAX_RETRIES). */
export const MAX_RETRIES = 2;

export interface JobAttemptFields {
  status: string;
  retry_count?: number;
  failed_on?: string[] | null;
}

/** The server's list format: "A", "A and B", "A, B and C". */
export function joinNames(names: string[]): string {
  return names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

/**
 * Plain text about a job's failed attempts, or null when there is nothing to say:
 * "Failed on A and B" when it failed on named machines, then "Retry n of 2" while a retry
 * is still pending (retry_count above 0 and the job is QUEUED or RENDERING).
 */
export function attemptNote(job: JobAttemptFields): string | null {
  const parts: string[] = [];
  const names = job.failed_on ?? [];
  if (names.length > 0) parts.push(`Failed on ${joinNames(names)}`);
  const retries = job.retry_count ?? 0;
  if (retries > 0 && (job.status === 'QUEUED' || job.status === 'RENDERING')) parts.push(`Retry ${retries} of ${MAX_RETRIES}`);
  return parts.length > 0 ? parts.join('. ') : null;
}

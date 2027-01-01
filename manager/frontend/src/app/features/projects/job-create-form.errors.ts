// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/**
 * Error-message parser for the job-create form.
 *
 * Translates DRF validation error bodies into user-facing snackbar
 * strings.  Recognizes:
 *
 *  - ``name`` / ``detail`` / ``non_field_errors`` — generic DRF fields.
 *  - ``asset_id`` — the scene refusals (Blender scenes SC-UP-6: the scene
 *    needs a newer Blender, a zip's .blend is not chosen, the scene must
 *    be uploaded again), then the frame keys (frames below 0 or above Blender's last, SC-UP-7, #645).
 *  - ``video_settings`` with the closed-vocabulary code
 *    ``video_assembly_unavailable`` (spec FR §131).  The contract is the
 *    code, not the prose — matching is on the literal string in the
 *    array, NOT on a translated message.  Any other ``video_settings``
 *    text is shown as sent.
 *
 * Falls through to a generic ``Failed to create job`` message for
 * unrecognized shapes.
 */

/** The frame fields whose refusals are shown as sent. */
const FRAME_KEYS = ['start_frame', 'end_frame', 'frame_step'];

/** The first message of a DRF field error list, else `undefined`. */
function firstMessage(value: unknown): string | undefined {
  return Array.isArray(value) && typeof value[0] === 'string' ? value[0] : undefined;
}

const VIDEO_ASSEMBLY_UNAVAILABLE_MSG =
  'The video part of Sethlans is still being fetched. Try again in a moment, ' +
  'or make no video for now.';

export function parseJobCreateError(
  errorBody: Record<string, unknown> | undefined,
): string {
  const nameMsg = (errorBody?.['name'] as string[] | undefined)?.[0];
  if (nameMsg) return nameMsg;

  const detailMsg = errorBody?.['detail'] as string | undefined;
  if (detailMsg) return detailMsg;

  const nonFieldMsg =
    (errorBody?.['non_field_errors'] as string[] | undefined)?.[0];
  if (nonFieldMsg) return nonFieldMsg;

  const sceneMsg = firstMessage(errorBody?.['asset_id']);
  if (sceneMsg) return sceneMsg;

  for (const key of FRAME_KEYS) {
    const frameMsg = firstMessage(errorBody?.[key]);
    if (frameMsg) return frameMsg;
  }

  const videoErrors = errorBody?.['video_settings'];
  if (Array.isArray(videoErrors) && videoErrors.length > 0) {
    if (videoErrors.includes('video_assembly_unavailable')) {
      return VIDEO_ASSEMBLY_UNAVAILABLE_MSG;
    }
    return `Video settings rejected: ${videoErrors[0]}`;
  }

  return 'Failed to create job';
}

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Utility for parsing render time from Blender stdout output.
"""
import logging
import math
import re

logger = logging.getLogger(__name__)

_TIME_LINE_REGEX = re.compile(r"Time: (?:(\d{2}):)?(\d{2}):(\d{2}\.\d{2})")


def parse_render_time(stdout_text):
    """
    Parses Blender's stdout log content to find the total render time by
    finding the unique final summary line containing "(Saving:)".

    Args:
        stdout_text (str): The full stdout log from the Blender subprocess.

    Returns:
        int or None: The total render time in seconds, rounded up to the nearest
                     whole number, or None if the time could not be parsed.
    """
    for line in stdout_text.splitlines():
        if "(Saving:" in line:
            match = _TIME_LINE_REGEX.search(line)
            if match:
                try:
                    hours_str, minutes_str, seconds_str = match.groups()
                    hours = int(hours_str) if hours_str else 0
                    minutes = int(minutes_str)
                    seconds = float(seconds_str)
                    total_seconds = int(
                        math.ceil(
                            (hours * 3600) + (minutes * 60) + seconds
                        )
                    )
                    logger.info(
                        "Parsed render time: %d seconds from line: '%s'",
                        total_seconds, line.strip()
                    )
                    return total_seconds
                except (IndexError, ValueError) as e:
                    logger.warning(
                        "Found summary line but failed to parse "
                        "time: '%s' - %s", line.strip(), e
                    )
                    return None
    logger.warning(
        "Could not find the final 'Time: ... (Saving: ...)' "
        "summary line in the render output."
    )
    return None


_FRAME_TIME_REGEX = re.compile(r"Time: (?:(\d{2}):)?(\d{2}):(\d{2}\.\d{2}) \(Saving: ")


def parse_frame_times(stdout_text):
    """
    Parses every per-frame ``Time: MM:SS.ss (Saving: ...)`` line of a multi-frame render (BM-7).

    A line counts only with ``Time: `` (with the space), the time and then ``(Saving: ``: Blender 4.5's
    progress lines carry ``Time:00:05.38`` with no space and are not per-frame lines. Blender 5.x puts a
    log prefix before the line, which the search skips.

    Returns:
        list[float]: one time in seconds (hundredths kept) per frame, in output order.
    """
    times = []
    for line in stdout_text.splitlines():
        match = _FRAME_TIME_REGEX.search(line)
        if match:
            hours, minutes, seconds = match.groups()
            times.append(int(hours or 0) * 3600 + int(minutes) * 60 + float(seconds))
    return times

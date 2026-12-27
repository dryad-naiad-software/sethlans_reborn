# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Sentences for people with a project's own words in them (#755).

A project is untrusted: its names may be endless, hold line breaks or
characters a database refuses. ``say`` cleans and cuts every value that goes
into a sentence, so the sentence and its advice stay whole; ``listed`` keeps
a list of sentences short.
"""
from typing import Iterable, Tuple

from shared.unreal.shots_result import clean_text

MAX_NAME = 100        # characters of one name or path inside a sentence
MAX_LOG_TEXT = 300   # of a text that is compared or shown on its own
MAX_SENTENCES = 20
MAX_SENTENCE = 1000


def clean(text: str, limit: int = MAX_NAME) -> str:
    """``text`` without control characters, cut to ``limit`` characters."""
    text = clean_text(text[:2 * limit])
    return text if len(text) <= limit else text[:limit - 3] + '...'


def say(sentence: str, **values: str) -> str:
    return sentence.format(**{name: clean(value) for name, value in values.items()})


def listed(sentences: Iterable[str]) -> Tuple[str, ...]:
    """Each sentence once, the first few, and how many more there are."""
    kept = tuple(dict.fromkeys(clean(sentence, MAX_SENTENCE) for sentence in sentences))
    more = len(kept) - MAX_SENTENCES
    return kept if more <= 0 else (*kept[:MAX_SENTENCES], f"... and {more} more.")

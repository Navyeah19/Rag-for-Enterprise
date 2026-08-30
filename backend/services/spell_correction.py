"""Generic spelling/typing correction for user queries.

The corrector is deliberately conservative:

- It only fixes *obvious* typos: a word is replaced only when the best
  dictionary candidate is far more frequent than every alternative at edit
  distance 1, and that candidate is itself a common English word.
- It never adds or removes words, so it cannot invent content that was not
  typed (no hallucinated words).
- Words already in the dictionary are left exactly as typed, so already-correct
  text is never rewritten.
- Words that look like proper nouns (capitalized mid-sentence), acronyms, or
  identifiers are skipped, so entity and project names are preserved.

All behaviour is driven by the generic English frequency data bundled with
``pyspellchecker``. No domain words, entities, or questions are hardcoded.
"""

import logging
import re

try:
    from spellchecker import SpellChecker

    _CORRECTOR = SpellChecker(language="en", distance=1)
    _WORD_FREQUENCY = _CORRECTOR.word_frequency
except ImportError:  # pragma: no cover
    SpellChecker = None
    _CORRECTOR = None
    _WORD_FREQUENCY = None

# Tokens are split into alphabetic runs and everything else (spaces,
# punctuation, digits) so replacements happen word-by-word in place.
_TOKEN_RE = re.compile(r"[A-Za-z]+|[^A-Za-z]+")

# The bundled corpus reports normalized counts; a word with a count above this
# floor is assumed to be a known English word and is never changed.
_KNOWN_WORD_FLOOR = 5000

# Candidate frequency floors by position. Sentence-initial words need a very
# common replacement so capitalized names are never rewritten; short words
# (length 3) need an extremely common replacement to avoid mangling
# abbreviations like "api".
_CAPITAL_CANDIDATE_FLOOR = 150_000
_LOWER_CANDIDATE_FLOOR = 8_000
_SHORT_CANDIDATE_FLOOR = 5_000_000

# The best candidate must outrank the runner-up by at least this factor.
_DOMINANCE_RATIO = 2.0


def correct_query(text):
    """Return ``text`` with obvious spelling errors fixed in place.

    The output preserves the exact words, spacing, punctuation, and casing of
    the input except for the token-level replacements made by
    ``_correct_word``. Empty input is returned unchanged.
    """
    if not text or not text.strip() or _CORRECTOR is None:
        return text

    sentence_start = True
    corrected = []
    for token in _TOKEN_RE.findall(text):
        if token and token[0].isalpha():
            corrected.append(_correct_word(token, sentence_start))
            sentence_start = False
        else:
            corrected.append(token)
            if any(char in token for char in ".!?"):
                sentence_start = True

    return "".join(corrected)


def _correct_word(word, sentence_start):
    """Return ``word`` unchanged unless a correction is unmistakable."""
    if len(word) < 3:
        return word
    if not word.isalpha():
        return word
    if word.isupper():
        # Acronym or code identifier.
        return word
    if not sentence_start and word[0].isupper():
        # Capitalized mid-sentence: almost certainly a name or entity.
        return word

    lower = word.lower()
    known_frequency = _WORD_FREQUENCY[lower]
    if known_frequency >= _KNOWN_WORD_FLOOR:
        # Already-correct text; never rewrite it.
        return word
    if known_frequency > 0:
        # Present in the dictionary but rare; not an obvious typo.
        return word

    candidates = _CORRECTOR.candidates(lower)
    if not candidates:
        return word

    ranked = sorted(candidates, key=lambda candidate: _WORD_FREQUENCY[candidate], reverse=True)
    best = ranked[0]
    if best == lower:
        return word

    best_frequency = _WORD_FREQUENCY[best]
    second_frequency = _WORD_FREQUENCY[ranked[1]] if len(ranked) > 1 else 0

    floor = _SHORT_CANDIDATE_FLOOR if len(word) == 3 else (
        _CAPITAL_CANDIDATE_FLOOR if (sentence_start and word[0].isupper()) else _LOWER_CANDIDATE_FLOOR
    )
    if best_frequency < floor:
        return word
    if second_frequency and best_frequency < second_frequency * _DOMINANCE_RATIO:
        return word

    return _restore_case(best, word)


def _restore_case(candidate, original):
    """Apply the original word's casing to the replacement."""
    if original[0].isupper():
        return candidate[:1].upper() + candidate[1:]
    return candidate

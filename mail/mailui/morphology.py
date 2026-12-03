"""Normalize Russian words for the secondary search index."""

import re
from functools import lru_cache
from threading import Lock

from pymorphy3 import MorphAnalyzer


# Exclude mixed words and numbers. Bound input to the analyzer, including OCR noise.
RUSSIAN_WORD = re.compile(r'(?<![^\W_])[а-яё]{2,64}(?![^\W_])', re.IGNORECASE)
_LOCK = Lock()
_analyzer = None


@lru_cache(maxsize=16384)
def _lemma(word):
    global _analyzer
    with _LOCK:
        if _analyzer is None:
            _analyzer = MorphAnalyzer(lang='ru')
    # Keep unknown words on the literal/prefix path; don't guess at OCR noise.
    if not _analyzer.word_is_known(word):
        return None
    return _analyzer.parse(word)[0].normal_form.replace('ё', 'е')


def russian_lemma(word):
    return _lemma(word.lower()) if RUSSIAN_WORD.fullmatch(word) else None


def russian_index_text(text):
    # MATCH only tests for term presence in this index; positions and counts aren't used.
    return ' '.join(sorted({lemma for word in RUSSIAN_WORD.finditer(text)
                           if (lemma := _lemma(word[0].lower()))}))

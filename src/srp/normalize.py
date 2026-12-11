"""
normalize.py -- the single definition of "the same DOI" and "the same title".

Two modules used to keep private copies of this logic, and they disagreed:

  - dedup.py decides which records are silently merged away as duplicates.
  - state.py builds the record_key that decides which records count as
    "already judged" across phases, and which included studies are the same
    study when phases are merged.

state.py's copy even carried the comment "normalization must match the repo's
dedup.py". It did not. dedup.py stripped only `https://doi.org/` and
`http://dx.doi.org/`, while state.py also stripped a bare `doi.org/`, so the two
returned different answers for the same DOI. When these disagree, a record can be
deduplicated under one identity and cached under another -- the kind of drift
that produces a wrong number in a published table with nothing in the logs to
explain it.

One definition, imported by both.
"""
from __future__ import annotations

import html
import re

# Matches every DOI prefix these APIs actually emit:
#   https://doi.org/10.x, http://dx.doi.org/10.x, www.doi.org/10.x, doi.org/10.x,
#   doi:10.x, "DOI: 10.x"
_DOI_PREFIX_RE = re.compile(
    r"^(?:https?://)?(?:dx\.|www\.)?doi\.org/"
    r"|^doi\s*:\s*",
    re.IGNORECASE,
)

# Sentence punctuation a DOI picks up when copied out of a reference list:
# "10.1002/ett.4150." at the end of a sentence, "10.1002/ett.4150," in a list.
_DOI_TRAILING_PUNCT = ".,;"
_DOI_BRACKETS = {")": "(", "]": "[", "}": "{"}


def _strip_doi_trailing(s: str) -> str:
    """Strip citation punctuation from the end of a DOI.

    Trailing periods, commas and semicolons are removed unconditionally:
    a DOI that genuinely ends in one of those characters is vanishingly
    rare next to a DOI copied from a reference list with the sentence
    punctuation still attached, and the copied form 404s at Crossref,
    branding a genuine citation fabricated (measured in the RQ1
    citation-verification benchmark, 2026-12-11: every trailing-period
    and trailing-comma variant failed). Closing brackets are removed
    only while they are unbalanced, so a DOI that legitimately contains
    a balanced parenthesised part, such as 10.1000/abc(def), keeps it,
    while "(10.1000/abc)." copied from running text unwraps cleanly.
    """
    while s:
        last = s[-1]
        if last in _DOI_TRAILING_PUNCT:
            s = s[:-1].rstrip()
        elif last in _DOI_BRACKETS and s.count(_DOI_BRACKETS[last]) < s.count(last):
            s = s[:-1].rstrip()
        else:
            break
    return s


def normalize_doi(doi) -> str:
    """Reduce any DOI form to a bare, lowercased DOI. Non-values become ""."""
    if doi is None:
        return ""
    s = str(doi).strip()
    if not s or s.lower() == "nan":
        return ""
    s = _strip_doi_trailing(_DOI_PREFIX_RE.sub("", s.lower()).strip())
    # Unwrap one layer of surrounding brackets/quotes from running text,
    # e.g. "(10.1002/ett.4150)" or "<10.1002/ett.4150>".
    if len(s) >= 2 and (s[0], s[-1]) in {("(", ")"), ("[", "]"), ("<", ">"),
                                         ('"', '"'), ("'", "'")}:
        s = s[1:-1].strip()
    return _strip_doi_trailing(s)


_TAG_RE = re.compile(r"<[^>]+>")


def strip_markup(title) -> str:
    """Remove HTML markup and decode entities from a title.

    Crossref registered titles carry markup such as <i>...</i> around
    species names and <sub>...</sub> in formulae, sometimes entity-encoded
    (&lt;i&gt;). Left in, the tag names become title tokens and depress
    the similarity score until a genuine citation is flagged (RQ1
    benchmark, 2026-12-11: 20 of 60 markup hard-genuine rows flagged).
    Tags are removed with no replacement so MoSe<sub>2</sub> becomes
    MoSe2, the form a claimed title uses; entities are decoded before
    and after tag removal so both raw and encoded markup are caught.
    """
    if title is None:
        return ""
    s = html.unescape(str(title))
    s = _TAG_RE.sub("", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def normalize_title(title) -> str:
    """Lowercase, strip punctuation, collapse whitespace -- for matching only,
    never for display. Non-values become ""."""
    if title is None:
        return ""
    s = strip_markup(title)
    if not s or s.lower() == "nan":
        return ""
    s = re.sub(r"[^a-z0-9\s]", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def record_key(doi, title) -> str:
    """Stable cross-phase identity for a record: DOI if there is one, else title.

    Deliberately NOT the `id` column -- ids are positional and search.py renumbers
    them on every run, so they are not stable across phases or re-runs.
    """
    k = normalize_doi(doi)
    if k:
        return "doi:" + k
    t = normalize_title(title)
    if t:
        return "title:" + t
    return ""

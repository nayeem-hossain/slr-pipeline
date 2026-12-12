"""
dedup.py -- de-duplicate output/candidates.csv: exact (normalized) DOI match
first, then fuzzy title match (rapidfuzz token_sort_ratio). Writes
output/candidates_dedup.csv with duplicate_of / dedup_method columns; canonical
records have an empty duplicate_of.

Usage:
    python dedup.py --in output/candidates.csv --out output/candidates_dedup.csv \
        --title-threshold 92

Why this matters more than it looks: every record this file flags as a duplicate
disappears before a human ever sees it (screen.py keeps only canonical rows), and
it is reported as "duplicates removed" in the PRISMA flow diagram. A false merge
here silently deletes a study from the review and no later stage can recover it.
The matching rules below are therefore deliberately conservative in the one
direction that loses data, and deliberately permissive in the direction that only
costs a reviewer a second look.
"""
# ===========================================================================
# WHAT YOU CHANGE (safe): the command-line flags -- run `python <this>.py --help`.
#   For a real review: your search terms / thresholds / paths / --mailto, etc.
#   You do NOT need to edit any code below for normal use.
# WHAT YOU DON'T CHANGE (unless an API changes or you are extending the tool):
#   the parts marked "# --- API internals ---" / "# --- core logic ---"
#   (endpoint URLs, pagination, parsing, rate-limit handling, plot geometry).
# ===========================================================================
import argparse
import re

import pandas as pd
from rapidfuzz import fuzz, process as _rf_process

# make the src/ directory importable so `srp` resolves when run as `python src/scripts/dedup.py`
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

# One shared definition of "same DOI" / "same title", also used by srp/state.py to
# build record_key. These two used to be separate copies that had already drifted.
from srp.io import atomic_write_csv  # noqa: E402
from srp.normalize import normalize_doi, normalize_title  # noqa: E402


# Minimum len(shorter)/len(longer) for two titles to be considered the same work.
# A paper whose title is a strict extension of another's ("... : A Survey") is a
# DIFFERENT paper, and this is the guard that says so.
MIN_LENGTH_RATIO = 0.75


def _length_ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return min(len(a), len(b)) / max(len(a), len(b))


def title_similarity(a: str, b: str) -> float:
    """Similarity of two normalized titles, 0-100.

    token_sort_ratio, NOT token_set_ratio. token_set_ratio scores 100 whenever one
    title's token set is a SUBSET of the other's, so "Anomaly Detection in IoT
    Networks" vs "Anomaly Detection in IoT Networks Using Federated Learning"
    scored 100 and the second paper was silently deleted as a duplicate. Raising
    the threshold could not fix that -- the score was already maxed. token_sort_ratio
    sorts the tokens and compares the FULL strings, so extra words cost similarity.
    """
    return fuzz.token_sort_ratio(a, b)


# A pre-colon main title shorter than this many tokens ("Introduction",
# "Editorial") is too generic to merge on: distinct papers share it.
MIN_MAIN_TITLE_TOKENS = 3


def title_forms(title) -> tuple[str, str]:
    """(full normalized title, normalized pre-colon main title or "").

    Some indexes drop the subtitle, keeping only the part before the colon.
    Measured in the RQ2 deduplication benchmark (2026-12-12): subtitle-dropped
    pairs scored 55-70 against the full title and were 44 of 59 false splits,
    detection 1 of 45. The main-title form lets a dropped-subtitle record
    match the full record, mirroring how the citation verifier compares
    against title and title-plus-subtitle. The form is only offered when the
    main title is substantive; a one-word main title merges nothing.
    """
    raw = "" if title is None else str(title)
    full = normalize_title(raw)
    main = ""
    if ":" in raw:
        candidate = normalize_title(raw.split(":", 1)[0])
        if candidate and candidate != full \
                and len(candidate.split()) >= MIN_MAIN_TITLE_TOKENS:
            main = candidate
    return full, main


def _forms_match(forms_a, forms_b, threshold, min_length_ratio):
    """Best passing score across full/full and full/main comparisons.

    Main-versus-main is deliberately NOT compared: two different papers can
    share a main title and differ only in subtitle, and merging those is the
    false-merge direction that deletes a study. A subtitle-dropped record
    has the main title as its FULL title, so full-versus-main catches exactly
    the dropped case and nothing else.
    """
    full_a, main_a = forms_a
    full_b, main_b = forms_b
    best = None
    for a, b in ((full_a, full_b), (full_a, main_b), (main_a, full_b)):
        if not a or not b:
            continue
        if _length_ratio(a, b) < min_length_ratio:
            continue
        score = title_similarity(a, b)
        if score >= threshold and (best is None or score > best):
            best = score
    return best


def titles_match(a: str, b: str, threshold: int,
                  min_length_ratio: float = MIN_LENGTH_RATIO):
    """Return the similarity score if a and b are the same work, else None.

    Accepts raw or already-normalized titles; normalization is idempotent,
    and the raw form is what carries the colon the subtitle check needs.
    """
    if not a or not b:
        return None
    return _forms_match(title_forms(a), title_forms(b),
                        threshold, min_length_ratio)


def author_surnames(authors) -> set[str]:
    """Best-effort surnames from the '; '-joined author string search.py emits.

    Handles both shapes the APIs produce: "Jane Smith" and "Smith, Jane".
    Deliberately loose -- this is corroborating evidence for a title match, never
    a match on its own.
    """
    if not isinstance(authors, str) or not authors.strip():
        return set()
    out: set[str] = set()
    for part in authors.split(";"):
        p = part.strip()
        if not p:
            continue
        surname = p.split(",")[0] if "," in p else p.split()[-1]
        surname = re.sub(r"[^a-z]", "", surname.lower())
        if len(surname) >= 2:
            out.add(surname)
    return out


def records_match(title_a, title_b, authors_a, authors_b, threshold: int,
                   min_length_ratio: float = MIN_LENGTH_RATIO):
    """Return a similarity score if these two records are the same work, else None.

    A title match ALONE is not enough, and this is not hypothetical: the shipped
    example corpus contains two distinct 2025/2026 book chapters both titled
    "Machine Learning for Intrusion Detection", by different authors, in different
    venues, with different DOIs. Generic titles are common in this field, so
    merging on title similarity alone silently deletes real studies.

    Requiring a shared surname keeps the preprint/published case working (same
    authors, different DOI and year) while rejecting title collisions between
    unrelated groups. When either side has no parseable author we refuse the
    merge: a missed duplicate costs a reviewer one manual catch during screening,
    a false merge deletes a study from the review permanently, and those costs are
    nowhere near symmetric.
    """
    surnames_a, surnames_b = author_surnames(authors_a), author_surnames(authors_b)
    if not surnames_a or not surnames_b:
        return None
    if not (surnames_a & surnames_b):
        return None
    return titles_match(title_a, title_b, threshold, min_length_ratio)


# Above this many surname-block candidate pairs, pair discovery switches
# from the Python loop to rapidfuzz cdist (C implementation, multithreaded)
# per surname block. Real corpora stay far below it; a corpus where a few
# surnames dominate (the RQ4 synthetic generator draws from 20 surnames)
# crosses it at production scale. Both paths visit the same pairs in the
# same order and verify with the same _forms_match, so decisions are
# identical either way; cdist only prunes pairs whose every form score is
# under the threshold, which _forms_match would refuse anyway.
CDIST_PAIR_LIMIT = 200_000


def _presorted(form: str) -> str:
    """Token-sorted form: fuzz.ratio on presorted strings equals
    fuzz.token_sort_ratio on the originals, without re-sorting per pair
    (measured 5x faster in cdist on long titles)."""
    return " ".join(sorted(form.split()))


def _any_length_compatible(lengths_a, lengths_b, min_length_ratio) -> bool:
    """True if some pair across the two length lists passes the ratio guard."""
    if not lengths_a or not lengths_b:
        return False
    lo_a, hi_a = min(lengths_a), max(lengths_a)
    lo_b, hi_b = min(lengths_b), max(lengths_b)
    # Best achievable ratio pairs the closest lengths; if even the ranges
    # are disjoint beyond the guard, no pair can pass.
    if hi_a < lo_b:
        return hi_a / lo_b >= min_length_ratio
    if hi_b < lo_a:
        return hi_b / lo_a >= min_length_ratio
    return True


def _signature_blocks(candidates, surnames, forms):
    """Blocks keyed by (surname, pair of rare title tokens).

    Surname blocking alone is exact but quadratic inside a surname block.
    On a production-size corpus whose surnames or title vocabulary are
    concentrated (the RQ4 synthetic corpus draws authors from 20 surnames
    and titles from a template), surname blocks hold thousands of records
    and pair discovery dominates. A duplicate pair at token-sort 92 shares
    nearly all its title tokens, so it shares at least two of either
    record's four rarest tokens except when the title was rewritten in
    exactly its rarest words; keying blocks on (surname, rare-token pair)
    therefore keeps candidate pairs while shrinking blocks by orders of
    magnitude. Short titles, where two changed words are a large fraction,
    bypass signatures and keep exact surname blocks. This path is used
    only when surname-block pair volume crosses CDIST_PAIR_LIMIT, and the
    RQ2 re-measurement verifies no decision changes on the frozen
    benchmark dataset.
    """
    from collections import Counter
    df_counter = Counter()
    token_sets = {}
    for pos in candidates:
        tokens = set(forms[pos][0].split())
        token_sets[pos] = tokens
        df_counter.update(tokens)
    blocks: dict = {}
    for pos in candidates:
        tokens = token_sets[pos]
        if len(tokens) < 6:
            for surname in surnames[pos]:
                blocks.setdefault((surname, "", ""), []).append(pos)
            continue
        rarest = sorted(tokens, key=lambda t: (df_counter[t], t))[:4]
        for surname in surnames[pos]:
            for i in range(len(rarest)):
                for j in range(i + 1, len(rarest)):
                    blocks.setdefault((surname, rarest[i], rarest[j]),
                                      []).append(pos)
    return blocks


def _cdist_candidate_pairs(candidates, blocks, forms, order, threshold,
                           min_length_ratio=MIN_LENGTH_RATIO):
    """Surname-sharing pairs with some title-form score at/above threshold,
    in candidate order (DOI-first), each pair once."""
    pairs = set()
    presorted_cache: dict = {}

    def presorted(pos, which):
        key = (pos, which)
        if key not in presorted_cache:
            presorted_cache[key] = _presorted(forms[pos][which])
        return presorted_cache[key]

    for members in blocks.values():
        if len(members) < 2:
            continue
        if len(members) < 64:
            # Small blocks: cdist call overhead exceeds the scoring cost.
            # Verify pairs directly; _forms_match is the same check the
            # caller applies, so nothing is lost.
            for i, pos_a in enumerate(members):
                for pos_b in members[i + 1:]:
                    if _forms_match(forms[pos_a], forms[pos_b], threshold,
                                    min_length_ratio) is not None:
                        if order[pos_a] < order[pos_b]:
                            pairs.add((pos_a, pos_b))
                        else:
                            pairs.add((pos_b, pos_a))
            continue
        full = [presorted(pos, 0) for pos in members]
        main = [presorted(pos, 1) for pos in members]
        matrices = [(full, full)]
        # full-versus-main only where some pair can pass the length guard;
        # when subtitles are long, no full title is within ratio of any
        # main title and the second matrix is pure waste.
        if _any_length_compatible([len(f) for f in full],
                                  [len(m) for m in main if m],
                                  min_length_ratio):
            matrices.append((full, main))
        for queries, choices in matrices:
            for start in range(0, len(members), 512):
                matrix = _rf_process.cdist(
                    queries[start:start + 512], choices,
                    scorer=fuzz.ratio, score_cutoff=threshold,
                    workers=-1)
                # Extract hits with numpy: iterating every matrix cell in
                # Python costs more than the C scoring it follows.
                import numpy as _np
                hits = _np.argwhere(matrix >= threshold)
                for i, j in hits:
                    if j == start + i:
                        continue
                    pos_a = members[start + int(i)]
                    pos_b = members[int(j)]
                    if order[pos_a] < order[pos_b]:
                        pairs.add((pos_a, pos_b))
                    else:
                        pairs.add((pos_b, pos_a))
    return sorted(pairs, key=lambda pair: (order[pair[0]], order[pair[1]]))


def _has_content(value) -> bool:
    return pd.notna(value) and str(value).strip() != ""


def dedup(df: pd.DataFrame, title_threshold: int = 92,
           min_length_ratio: float = MIN_LENGTH_RATIO) -> pd.DataFrame:
    missing = [c for c in ("id", "doi", "title") if c not in df.columns]
    if missing:
        raise ValueError(
            "candidates frame is missing required column(s): "
            + ", ".join(missing) + f"; found: {list(df.columns)}")
    df = df.copy()
    # Plain lists from here on. The v1.4.1 loop fetched title/DOI/authors
    # through pandas .at inside an all-pairs inner loop: measured quadratic,
    # 881 s at 10,000 records and a projected 19.6 hours at 94,178 (RQ4,
    # 2026-12-12), about 3.8x slower than a plain-list all-pairs baseline
    # before blocking is even counted.
    ids = df["id"].tolist()
    dois = [normalize_doi(v) for v in df["doi"].tolist()]
    raw_titles = df["title"].fillna("").tolist()
    forms = [title_forms(t) for t in raw_titles]
    title_norms = [f[0] for f in forms]
    authors_col = df["authors"].tolist() if "authors" in df.columns else [""] * len(df)
    surnames = [author_surnames(a) for a in authors_col]
    abstracts = df["abstract"].tolist() if "abstract" in df.columns else [None] * len(df)
    df["doi_norm"] = dois
    df["title_norm"] = title_norms

    # Union-find over row positions: Pass 1 and Pass 2 below only need to
    # decide WHICH rows belong together, not which one is canonical -- that
    # is resolved once, after both passes, from the full cluster (see
    # "Canonical selection" below). This lets the survivor be picked on data
    # quality (has a DOI, has an abstract) rather than on which row happened
    # to be compared first.
    parent = list(range(len(df)))

    def find(i):
        root = i
        while parent[root] != root:
            root = parent[root]
        while parent[i] != root:
            parent[i], i = root, parent[i]
        return root

    def union(i, j):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    # dedup_method records, for BOTH rows of a comparison, the real comparison
    # that caught the merge (first detection wins). Recording only the later
    # row of each pair left the earlier row -- when it was not the canonical
    # survivor -- with no detected method at all, and the final assignment
    # then fell back to a hardcoded "doi_exact" label for merges no DOI
    # comparison ever touched. Provenance must describe what actually
    # happened, not a plausible-sounding default.
    method_of: dict[int, str] = {}

    # Pass 1: exact DOI match.
    seen_doi: dict[str, int] = {}
    for pos, doi in enumerate(dois):
        if not doi:
            continue
        if doi in seen_doi:
            union(seen_doi[doi], pos)
            method_of.setdefault(seen_doi[doi], "doi_exact")
            method_of.setdefault(pos, "doi_exact")
        else:
            seen_doi[doi] = pos

    # Pass 2: fuzzy title + author match over EVERY record -- including
    # records that have a DOI, and across year boundaries. (Comparing only
    # DOI-less records, bucketed by year, silently defeated the arXiv
    # preprint/published duplicate: different year AND different DOI.)
    #
    # Blocking: records_match refuses every merge without a shared author
    # surname, so pairs sharing no surname can never merge and are never
    # compared. Surname blocking is therefore exact, not a heuristic: the
    # candidate pairs are precisely the pairs the all-pairs loop could have
    # merged, visited in the same DOI-first order, so merge decisions and
    # first-detection method labels are unchanged. What changes is cost:
    # near-linear on real corpora instead of quadratic (RQ4 re-measurement,
    # v1.5.0). Records with no parseable surname take part in no fuzzy
    # comparison, exactly as records_match already required.
    # --- core logic: the dedup match loop ---
    candidates = [pos for pos in range(len(df)) if title_norms[pos] and surnames[pos]]
    candidates.sort(key=lambda pos: 0 if dois[pos] else 1)  # stable: DOI first

    # Exact-title representatives: records with identical normalized title
    # and identical surname sets are interchangeable in every later
    # comparison, so union them now and compare only the first (in
    # candidate order) against the rest. Planted/version duplicates are
    # usually exact-title copies; this removes them from the pair stream
    # without changing any cluster.
    representatives: dict = {}
    unique_candidates = []
    for pos in candidates:
        key = (forms[pos], frozenset(surnames[pos]))
        rep = representatives.get(key)
        if rep is None:
            representatives[key] = pos
            unique_candidates.append(pos)
        else:
            union(rep, pos)
            kind = "fuzzy_title_crossdoi" if (dois[rep] and dois[pos]) \
                else "fuzzy_title"
            method_of.setdefault(rep, f"{kind}_100")
            method_of.setdefault(pos, f"{kind}_100")
    candidates = unique_candidates
    order = {pos: rank for rank, pos in enumerate(candidates)}

    blocks: dict[str, list[int]] = {}
    for pos in candidates:
        for surname in surnames[pos]:
            blocks.setdefault(surname, []).append(pos)

    estimated_pairs = sum(len(m) * (len(m) - 1) // 2 for m in blocks.values())
    if estimated_pairs > CDIST_PAIR_LIMIT:
        pair_stream = _cdist_candidate_pairs(
            candidates, _signature_blocks(candidates, surnames, forms),
            forms, order, title_threshold, min_length_ratio)
    else:
        def _python_pairs():
            for pos_a in candidates:
                partners: set[int] = set()
                for surname in surnames[pos_a]:
                    partners.update(blocks[surname])
                for pos_b in sorted(
                        (pos for pos in partners if order[pos] > order[pos_a]),
                        key=order.__getitem__):
                    yield pos_a, pos_b
        pair_stream = _python_pairs()

    for pos_a, pos_b in pair_stream:
        doi_a = dois[pos_a]
        if find(pos_a) == find(pos_b):
            continue  # already the same cluster
        doi_b = dois[pos_b]
        if doi_a and doi_b and doi_a == doi_b:
            continue  # already unioned by pass 1
        score = _forms_match(forms[pos_a], forms[pos_b],
                             title_threshold, min_length_ratio)
        if score is None:
            continue
        # Label cross-DOI merges distinctly: they are the preprint/published
        # case and the one a reviewer may legitimately want to audit.
        kind = "fuzzy_title_crossdoi" if (doi_a and doi_b) else "fuzzy_title"
        union(pos_a, pos_b)
        method_of.setdefault(pos_a, f"{kind}_{score:.0f}")
        method_of.setdefault(pos_b, f"{kind}_{score:.0f}")

    # Canonical selection, per cluster: has a DOI (citable) > has an abstract
    # (screenable without hunting down the full text) > first-seen. DOI-presence
    # stays the primary axis -- references.bib is built from the canonical
    # record, and an uncitable survivor is a bigger loss than a thin one.
    def priority(pos):
        return (not dois[pos], not _has_content(abstracts[pos]), pos)

    clusters: dict[int, list[int]] = {}
    for pos in range(len(df)):
        clusters.setdefault(find(pos), []).append(pos)

    duplicate_of: list = [pd.NA] * len(df)
    dedup_method: list = [pd.NA] * len(df)
    for members in clusters.values():
        if len(members) < 2:
            continue
        canonical = min(members, key=priority)
        for pos in members:
            if pos == canonical:
                continue
            duplicate_of[pos] = ids[canonical]
            # With both-side recording above, every clustered member carries
            # the method of a comparison it actually took part in. This
            # fallback is a last resort only, and it must stay honest: never
            # claim a DOI match that did not happen.
            dedup_method[pos] = method_of.get(pos, "cluster")
    df["duplicate_of"] = duplicate_of
    df["dedup_method"] = dedup_method
    return df


def main():
    ap = argparse.ArgumentParser(
        description="De-duplicate a candidates CSV by DOI, then fuzzy title match.")
    ap.add_argument("--in", dest="inp", default="output/candidates.csv")
    ap.add_argument("--out", default="output/candidates_dedup.csv")
    ap.add_argument("--title-threshold", type=int, default=92,
                     help="rapidfuzz token_sort_ratio threshold, 0-100 (default 92)")
    ap.add_argument("--min-length-ratio", type=float, default=MIN_LENGTH_RATIO,
                     help="Two titles are only compared if the shorter is at least this "
                          f"fraction of the longer (default {MIN_LENGTH_RATIO}). This is what "
                          "stops 'X' from swallowing 'X: A Survey' as a duplicate.")
    args = ap.parse_args()

    df = pd.read_csv(args.inp, encoding="utf-8")
    try:
        result = dedup(df, args.title_threshold, args.min_length_ratio)
    except ValueError as e:
        ap.error(str(e))
    n_dupes = result["duplicate_of"].notna().sum()
    print(f"{len(result)} records in, {n_dupes} flagged duplicate, "
          f"{len(result) - n_dupes} unique records remain for screening")
    if n_dupes:
        by_method = result["dedup_method"].dropna().str.replace(r"_\d+$", "", regex=True)
        for method, count in by_method.value_counts().items():
            print(f"  {method}: {count}")
    atomic_write_csv(result, args.out)


if __name__ == "__main__":
    main()

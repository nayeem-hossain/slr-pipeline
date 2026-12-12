"""
verify_citations.py -- deterministic DOI verification against Crossref. This is
the fabricated-citation guard: it resolves each DOI you give it and checks that
the title you claim for it actually matches what the DOI resolves to. Use this,
not an LLM, to check citations -- an LLM asked "is this citation real?" will
confidently confirm a fabricated one; a script that actually resolves the DOI
and diffs the metadata cannot.

Two input modes:

  1. A CSV of citations to check (e.g., your extraction matrix or a manuscript's
     reference list exported to CSV), with at minimum `doi` and `title` columns:

         python verify_citations.py --csv output/candidates_dedup.csv \
             --doi-col doi --title-col title

  2. A single ad hoc citation on the command line:

         python verify_citations.py --doi 10.1002/ett.4150 \
             --claimed-title "Network intrusion detection system: A systematic study of machine learning and deep learning approaches"

Exit code is 0 if every checked citation passes, 1 if any fails or errors --
convenient for wiring into a pre-submission check.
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
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests
from rapidfuzz import fuzz

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from srp.io import atomic_write_csv  # noqa: E402
from srp.normalize import normalize_doi, strip_markup  # noqa: E402

TITLE_MATCH_THRESHOLD = 85


# --- API internals: leave unless the API changes ---
def _crossref_headers() -> dict:
    """Crossref's polite pool asks API clients to identify themselves with a
    contact mailto in the User-Agent. The address comes from the same MAILTO
    environment variable the rest of the pipeline is configured with."""
    mailto = os.environ.get("MAILTO", "").strip()
    ua = "slr-pipeline verify_citations"
    if mailto:
        ua += f" (mailto:{mailto})"
    return {"User-Agent": ua}


def crossref_lookup(doi: str) -> tuple[bool, str, str, str]:
    """Returns (resolved, real_title, real_subtitle, real_authors_str).

    The subtitle comes back separately because Crossref stores it in its
    own field: a claimed title that includes the subtitle after a colon
    mismatches the title field alone and a genuine citation gets flagged
    (RQ1 benchmark, 2026-12-11). verify_one scores both forms.

    The DOI is URL-encoded before it enters the request path: DOIs may
    contain characters ('#', '?', spaces) that would otherwise truncate or
    corrupt the URL and turn a real citation into a 404.
    """
    url = "https://api.crossref.org/works/" + quote(doi, safe="/")
    try:
        r = requests.get(url, headers=_crossref_headers(), timeout=20)
    except requests.RequestException as e:
        return False, "", "", f"request error: {e}"
    if r.status_code != 200:
        return False, "", "", f"http {r.status_code}"
    try:
        # The try covers r.json(), not just the request. Crossref can answer 200
        # with an HTML maintenance page, and an uncaught JSONDecodeError here used
        # to kill the script -- which exits 1, which the orchestrator was told to
        # treat as success. The fabricated-citation guard would then report "done"
        # having never run.
        msg = r.json().get("message", {})
    except ValueError as e:
        return False, "", "", f"non-JSON response from Crossref: {e}"
    real_title = (msg.get("title") or [""])[0]
    real_subtitle = (msg.get("subtitle") or [""])[0]
    real_authors = "; ".join(a.get("family", "") for a in msg.get("author", []) if a.get("family"))
    return True, real_title, real_subtitle, real_authors


def verify_one(doi: str, claimed_title: str) -> dict:
    # DOIs arrive in whatever form they were copied in -- bare, "doi:...", or
    # a full doi.org URL. normalize_doi (the pipeline's single shared
    # implementation, also used by dedup and screening) reduces them to the
    # bare form; an un-normalized URL form 404s at Crossref and a genuine
    # citation gets branded fabricated.
    doi = normalize_doi(doi or "")
    claimed_title = (claimed_title or "").strip()
    if not doi:
        return {"doi": doi, "claimed_title": claimed_title, "status": "SKIP",
                "detail": "no DOI given", "title_score": ""}

    resolved, real_title, real_subtitle, real_authors = crossref_lookup(doi)
    if not resolved:
        return {"doi": doi, "claimed_title": claimed_title, "status": "FAIL",
                "detail": f"DOI does not resolve on Crossref ({real_authors}) "
                          f"-- likely fabricated or mistyped", "title_score": ""}

    # token_sort_ratio, not token_set_ratio: token_set scores a claimed title
    # that is merely a subset of the real title at 100 -- the same failure
    # mode dedup.py rejects token_set for. A guard against inflated citation
    # claims must not wave a truncated title through as a perfect match.
    #
    # Markup is stripped from both sides first: Crossref titles carry
    # <i>...</i> and entity-encoded tags whose names would otherwise count
    # as title tokens. The claimed title is scored against the registered
    # title and, when Crossref holds a separate subtitle, against
    # title+subtitle as well; the better score stands and the detail
    # records which form matched, so a subtitle-inclusive citation is not
    # flagged for Crossref's field split.
    claimed_clean = strip_markup(claimed_title).lower()
    real_clean = strip_markup(real_title)
    forms = [("title", real_clean)]
    subtitle_clean = strip_markup(real_subtitle)
    if subtitle_clean:
        forms.append(("title+subtitle", f"{real_clean}: {subtitle_clean}"))
    matched_form, matched_title, score = "title", real_clean, 0
    for form_name, form_title in forms:
        form_score = (round(fuzz.token_sort_ratio(claimed_clean, form_title.lower()), 1)
                      if claimed_clean else 0)
        if form_score > score:
            matched_form, matched_title, score = form_name, form_title, form_score
    ok = score >= TITLE_MATCH_THRESHOLD
    return {"doi": doi, "claimed_title": claimed_title, "status": "PASS" if ok else "FAIL",
            "detail": f'resolves to "{matched_title}" '
                      f'(matched {matched_form}; authors: {real_authors})',
            "title_score": score}


def main():
    ap = argparse.ArgumentParser(
        description="Verify that claimed citation titles match what their DOI "
                     "actually resolves to on Crossref (fabricated-citation guard).")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--csv", help="CSV file of citations to check")
    mode.add_argument("--doi", help="Single DOI to check")
    ap.add_argument("--doi-col", default="doi", help="DOI column name (CSV mode, default 'doi')")
    ap.add_argument("--title-col", default="title", help="Title column name (CSV mode, default 'title')")
    ap.add_argument("--claimed-title", help="Claimed title for the single-DOI mode")
    ap.add_argument("--limit", type=int, default=None, help="Check at most N rows (CSV mode)")
    ap.add_argument("--out", default=None, help="Optional path to write a results CSV")
    args = ap.parse_args()

    if args.doi and not args.claimed_title:
        ap.error("--claimed-title is required alongside --doi")

    results = []
    if args.doi:
        results.append(verify_one(args.doi, args.claimed_title))
    else:
        df = pd.read_csv(args.csv, encoding="utf-8")
        if args.doi_col not in df.columns or args.title_col not in df.columns:
            ap.error(f"CSV must contain '{args.doi_col}' and '{args.title_col}' columns; "
                      f"found: {list(df.columns)}")
        rows = df.head(args.limit) if args.limit else df
        for _, row in rows.iterrows():
            doi = row.get(args.doi_col)
            title = row.get(args.title_col)
            if pd.isna(doi) or not str(doi).strip():
                continue  # nothing to verify for records with no DOI
            result = verify_one(str(doi), str(title) if not pd.isna(title) else "")
            results.append(result)
            time.sleep(0.3)  # polite pacing against Crossref

    n_pass = sum(1 for r in results if r["status"] == "PASS")
    n_fail = sum(1 for r in results if r["status"] == "FAIL")
    n_skip = sum(1 for r in results if r["status"] == "SKIP")

    for r in results:
        print(f"[{r['status']}] {r['doi'] or '(no doi)'} -- {r['detail']}"
              + (f" (title match {r['title_score']}/100)" if r["title_score"] != "" else ""))

    print(f"\n{n_pass} passed, {n_fail} failed, {n_skip} skipped, {len(results)} checked total")

    if args.out:
        atomic_write_csv(pd.DataFrame(results), args.out)
        print(f"wrote results to {args.out}")

    # Exit codes are a contract with slr.py, which must be able to tell
    # "the guard ran and found bad citations" (a finding you act on) from
    # "the guard did not run" (a finding you must not mistake for a pass):
    #   0 = ran, every citation verified
    #   1 = ran, some citations FAILED  -- an expected, actionable outcome
    #   2 = did NOT run properly        -- see main()'s exception handler
    sys.exit(0 if n_fail == 0 else 1)


def _main_guarded() -> int:
    """Map any unexpected crash to exit 2.

    Exit 1 already means "ran, found failures", and slr.py accepts it as success
    for that reason -- so an uncaught exception exiting 1 was indistinguishable
    from a clean run. A guard that silently did not run is worse than one that
    fails loudly.
    """
    try:
        main()
        return 0
    except SystemExit as e:
        return int(e.code or 0)
    except Exception as e:  # noqa: BLE001 -- deliberate catch-all at the boundary
        print(f"ERROR: citation verification did not complete: "
               f"{type(e).__name__}: {e}", file=sys.stderr)
        print("This is NOT a pass. The fabricated-citation guard did not run.",
               file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(_main_guarded())

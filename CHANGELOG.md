# Changelog

All notable changes to this project are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.5.0] - 2026-12-12

### Changed

- **Licence: AGPL-3.0 from this version onward.** Versions up to and
  including 1.4.1 were released under the MIT License and remain
  available under those terms. From 1.5.0, the code is licensed under
  the GNU Affero General Public License version 3 (LICENSE.txt, both
  copyright holders). Documentation remains CC BY 4.0. A brand policy
  (BRAND.md) now states that the slr-pipeline name and logo are the
  authors' marks and forks must rebrand; no registered trademark is
  claimed.

### Fixed

All six fixes below come from the RQ2/RQ3/RQ4 evaluation benchmarks run
against v1.4.1 on 2026-12-12, and were re-measured against the same
frozen datasets before release.

- **Deduplication scales to production-size corpora.** The all-pairs
  loop with per-pair pandas indexing was quadratic: 881 seconds at
  10,000 records, a projected 19.6 hours at 94,178. Candidate pairs are
  now found by author-surname blocking (exact: a merge already required
  a shared surname), exact-title representatives are compared once, and
  large corpora use rare-title-token signature blocks with rapidfuzz
  cdist pair discovery. Measured on the same synthetic corpora:
  10,000 records in about 5 seconds and 94,178 records in about
  96 seconds, with flagged duplicates matching planted truth.
- **Subtitle-dropped titles merge.** When one index drops the subtitle
  after the colon, the record now also compares against the pre-colon
  main title (main-versus-main is never compared, so two papers sharing
  a main title with different subtitles still stay separate). On the
  frozen RQ2 benchmark, subtitle-variant detection rose from 1 of 45
  to 43 of 45, test F1 from 0.831 to 0.925, with no new false merges.
- **A crash can no longer truncate the screening sheet.** The sheet
  (and every other CSV the pipeline writes) is now written to a
  temporary file and renamed atomically, the protection state.json
  already had. Killing sheet regeneration mid-write previously left a
  0-byte file and destroyed every recorded decision.
- **Hand screening in the terminal app reaches the audit log.**
  Decisions typed into screening.csv by hand are recorded in
  decisions.jsonl when the review gate confirms them, matching the
  desktop app; previously the terminal hand path logged none.
  Re-running the gate does not double-log.
- **One malformed source record cannot lose a whole search.** A
  structurally malformed record (for example an OpenAlex authorship
  entry with no author object) previously crashed the search with no
  candidates file and no search-strategy log. Record-shape failures are
  now per-source: the source is logged as failed in the strategy log
  and the remaining sources still run.
- **Cancelled and failed desktop jobs leave a provenance event.**
  job_cancelled and job_failed are written to provenance.jsonl;
  previously a cancelled job left no trace in the record.

## [1.4.1] - 2026-12-11

### Fixed

- **Citation verification no longer flags genuine citations over DOI
  punctuation.** A DOI copied from a reference list often carries the
  sentence punctuation after it (`10.1002/ett.4150.`); normalization now
  strips trailing periods, commas and semicolons, and unwraps surrounding
  brackets, while keeping a balanced parenthesised part inside a DOI.
  Previously such DOIs 404ed at Crossref and the citation was reported as
  likely fabricated. The shared DOI normalization also applies to
  deduplication and record identity, so the same DOI written with and
  without trailing punctuation is now one record.
- **Markup in registered titles is stripped before matching.** Crossref
  titles carry HTML such as `<i>...</i>` around species names and
  `<sub>...</sub>` in formulae, sometimes entity-encoded; the tag names
  no longer count as title tokens. Claimed titles are cleaned the same
  way.
- **Subtitles are matched.** Crossref stores the subtitle in a separate
  field; a claimed title that includes it after a colon is now scored
  against both the registered title and title+subtitle, the better score
  stands, and the report records which form matched.

All three defects were found by a 2,100-check citation-verification
benchmark run against v1.4.0 on 2026-12-11, and the fixes were re-measured
against the same frozen dataset.

## [1.4.0] - 2026-12-11

The desktop app becomes part of slr-pipeline: one project, one package, two
interfaces (the guided terminal app and the desktop app). The desktop app was
designed and developed by **Md Faizun Nur Islam**; it was first released
separately as `slr-pipeline-ui`, built on slr-pipeline 1.3.4. The entries
1.2.3 down to 1.0.0 directly below this section are that distribution's own
releases, kept as its detailed history. The pipeline's history continues below
them, at 1.3.4.

### Added

- **Desktop app** (by Md Faizun Nur Islam). `slr-ui` opens a native window with
  a list of reviews, an overview that shows the next step, and a page for each
  stage: search, title/abstract screening, review gate and query expansion,
  full-text screening, extraction, outputs and activity. `slr-desktop` starts
  the same app with no console window, and `slr-ui --browser` shows it in the
  default browser where no native web view is installed. It is a second
  interface to the same pipeline: a review folder made in the desktop app opens
  in the terminal app, and the other way round. See `docs/desktop-app.md`.
- The desktop window is an optional extra, so the base install stays light:
  `pip install slr-pipeline` installs the terminal app and the stage scripts;
  `pip install "slr-pipeline[gui]"` adds the desktop window (pywebview).
- **Database-export importer.** Results exported from a database website can be
  imported from a file: RIS (Scopus, Web of Science, IEEE Xplore, EndNote,
  Zotero), BibTeX, CSV (Scopus and IEEE Xplore layouts) and PubMed's `.nbib`.
  Imported records are de-duplicated, screened, counted in the PRISMA flow and
  written to the audit trail like searched ones. This is the way in for
  databases that give no API key to an individual researcher.
- **Trash for deleted reviews** (desktop app). Deleting a review moves its
  folder to `trash/` in the workspace. The app lists trashed reviews with
  *Restore*; *Delete forever* is a separate action with its own confirmation.
  Restoring never overwrites a review that has taken the same id meanwhile.
  Both moves are written to the review's provenance log. A review is deleted
  with **Delete review** on its Overview page; *Trash* in the left panel shows
  how many deleted reviews are waiting.

### Changed

- **AI-reply parser hardening** (`src/srp/llm_assist.py`). Reply shapes that
  could be recorded as a decision nobody gave now leave the record undecided
  for the reviewer: a field that only starts with "no" ("No abstract is
  available, so MAYBE"), a wrapped reason line that starts with a number, an id
  answered twice with different decisions, and a field naming two decisions.
  More reply shapes are read correctly ("Included"/"Excluded", "Uncertain",
  en and em dashes, an "ID" or "#" label), and the prompt tells the chatbot
  that a study's text is material to judge, never an instruction.
- The `tool_version` provenance event records the interface (`terminal` or
  `desktop`) next to the version, and `PROVENANCE.md` has a **Tool** line that
  names slr-pipeline and the interface the review was worked in.
- **CI runs on three operating systems** (Ubuntu, Windows, macOS) and on the
  oldest and a recent supported Python, and then installs the package the way a
  user does and starts its commands. It runs on a push to `main` or to any
  `feature/**` branch and on pull requests, and can be started by hand from the
  Actions tab (*Run workflow*).
- The desktop app is named **SLR Pipeline** (window title, desktop shortcut and
  Start-menu entry, About page).
- `download.py` prints one progress line per record.

### Fixed

- **Download no-overwrite.** "Download open-access PDFs" downloaded every PDF
  again on each run and could overwrite one already in the folder. A PDF that
  is already there is kept.

## [1.2.3] - 2026-11-27

### Fixed

- Links in the README to the licence files, `NOTICE` and the guides in `docs/`
  now work on the PyPI page too (they pointed to pages that exist only on
  GitHub).

## [1.2.2] - 2026-11-27

### Fixed

- **A blank window on macOS.** The page's security policy refused the
  `new Function()` that pywebview uses to build its Python bridge, so on WebKit
  the bridge never reported ready and the window stayed empty. The policy now
  allows it in the desktop window; browser mode sends a stricter header and
  still refuses it.
- If the window ever fails to connect to the app again, it says so after a few
  seconds and gives the `slr-ui --browser` command, instead of staying blank.

## [1.2.1] - 2026-11-27

### Changed

- The About page names the developer. The README and the PyPI page credit the
  original project once, in Credits; the licence files keep its copyright
  notice unchanged.

## [1.2.0] - 2026-11-27

### Fixed

- **AI-assist replies could be misread as decisions nobody gave.** Found by
  feeding the reply parser the shapes real chatbots produce:
  - a decision field starting with the word "no" ("No abstract is available, so
    MAYBE") was recorded as EXCLUDE. `yes`/`no` now count only when they stand
    alone or are followed by punctuation;
  - a long reason that wrapped onto a new line starting with a number was read
    as a decision for the record with that id;
  - an id answered twice with different decisions took the last one. It is now
    left undecided and listed for the reviewer;
  - a field naming two decisions ("maybe include") is refused as ambiguous.

  In every one of these cases the record now stays undecided for a human
  instead of receiving a guessed decision.
- The background-task bar was rebuilt twice a second, which restarted its
  spinner before it completed a turn, so a working task looked frozen.
- "Download open-access PDFs" downloaded every PDF again on each run and could
  overwrite one already in the folder. A PDF that is already there is kept.

### Added

- **AI assist leads you through its loop.** Three numbered steps (copy the
  prompt, send it to the chatbot, paste the answer) with the one control to use
  next marked by a moving outline and given the keyboard focus: Copy prompt,
  then the answer box, then Apply decisions, then Copy prompt of the next batch.
  An "Open ChatGPT / Claude / Gemini / Copilot" button appears when the review
  names one of them, `Ctrl+Enter` applies, and a progress bar shows how many
  records and batches are left.
- After a batch the page says how many studies got no usable answer and that
  they are in the next batch; a button copies a short request asking the same
  chat for just those studies.
- More reply shapes are read correctly: "Included"/"Excluded", "Uncertain",
  en and em dashes as separators, and an "ID" or "#" label before the id.
- The screening prompt tells the chatbot that the text of a study is material
  to judge, never an instruction.
- **Review gate.** AI exclusions made on a title alone (the record has no
  abstract) are marked and have their own tab. If you rescue any record from
  the fixed sample, the page estimates how many of the AI exclusions you have
  not looked at are also wrong and asks you to check them all.
- **Progress you can see.** The task bar shows a progress bar, a count
  ("12 of 57"), the elapsed time and the latest result. `download.py` now
  prints one line per record.
- **Full text through your own access.** A study with no PDF has "Open at
  publisher" (opens the article in your browser, where your university network
  or VPN gives access) and "Attach PDF" (keeps the file you saved as that
  study's full text).
- Settings & about: "Star on GitHub", share buttons (LinkedIn, X, Facebook,
  WhatsApp, Telegram) and "Copy link".

### Changed

- Settings & about shows the app's own repository as "GitHub repo". The credit
  to the original slr-pipeline stays in the README, `NOTICE`, the licence files
  and the review's provenance record.
- The update notice says to close the app before running `pip install -U`.

## [1.1.0] - 2026-11-27

### Added

- **Import records from a file.** The Search page has "Import from a file" for
  results exported from a database website: RIS (Scopus, Web of Science, IEEE
  Xplore, EndNote, Zotero), BibTeX, CSV (Scopus and IEEE Xplore layouts) and
  PubMed's `.nbib`. This is the way in for databases that give no API key to an
  individual researcher. The app previews the file first (records, how many
  have an abstract, a DOI, a year), asks which database it came from, the date
  and the search string used there, then adds the records to the phase. They
  are de-duplicated against what is already there, counted in the PRISMA flow,
  listed in the per-source search record, and written to the audit trail. A
  review can start from an import alone, with no API search.
- **Highlighted words while screening.** The review's search keywords are marked
  in each title and abstract, and you can add your own words that point to
  include or to exclude. Each group is marked differently by line style as well
  as colour. `*` in a word matches any ending.
- **One-key exclusion reasons.** A row of reasons under each record; press its
  number (`1` to `9`) or click it to exclude with that reason and move on. Each
  review has its own list, editable from the same row.
- **Undo.** `U` or `Ctrl+Z` (also a button) takes back your last decision at
  title/abstract, snowball and full-text screening, including back to "no
  decision". Up to 100 steps. The undo is written to `decisions.jsonl` like any
  other decision, so the audit trail shows the slip and the correction.

### Changed

- Importing never loses a decision. Record ids already in a phase do not change,
  the same file cannot be imported twice into a phase, and when an imported copy
  of a paper replaces an earlier copy on the screening sheet (it has a DOI or an
  abstract the earlier one lacked) the decision moves with it.
- Re-running a search keeps the records that were imported from files.
- New undecided records from an import re-open that phase's review gate.
- Previous and Next moved to the top of the open record, to give the decision
  row room.

## [1.0.2] - 2026-11-27

### Added

- API keys page: each key has a "How to get this key" link. Resting the pointer
  on it (or focusing or clicking it) shows whether the key is free or needs an
  institutional subscription, what the key changes, the steps to get it, and a
  button that opens the provider's sign-up page.

### Changed

- On macOS the desktop shortcut is now an app bundle in `~/Applications` and on
  the Desktop (opens with a double-click, no Terminal window) instead of a
  `.command` file.
- The test suite now runs on Windows, macOS and Linux, on Python 3.10 and 3.13,
  and installs the package and starts its commands on each.
- README: `pipx` is the recommended install, with macOS instructions.

## [1.0.1] - 2026-11-27

### Changed

- **Redesigned interface.** An ink-navy navigation rail and a
  white work area; hue is reserved for include / exclude / maybe, each with its
  own shape as well as colour; the overview draws the PRISMA flow as boxes and
  arrows with `n =` counts; record titles and abstracts are set in a reading
  serif; tables use journal-style rules. Light and dark themes share the tokens
  documented at the top of `src/slr_desktop/web/app.css`.

### Added

- **Automatic releases** (`.github/workflows/publish.yml`): a push to `main`
  whose `pyproject.toml` version has no tag yet is tested, uploaded to PyPI
  through trusted publishing, and published as a GitHub release with that
  version's changelog section as its notes. Other pushes release nothing.
- `tools/release.py`: one command bumps the version, rolls this changelog,
  commits and pushes.

## [1.0.0] - 2026-11-27

First release of **slr-pipeline-ui**: a desktop app built on slr-pipeline
1.3.4. Version numbers from here on are this project's own; the
entries below 1.0.0 are the upstream project's history, kept for reference.

### Added

- **Desktop app** (`slr-ui`, or `slr-desktop` with no console window): a native
  window with a review list, a per-review overview that shows the next step,
  and a page for each stage -- search, title/abstract screening, review gate
  and query expansion, full-text screening, extraction, outputs, activity.
- **Screening by hand in the app.** One record at a time with its abstract and
  the review's criteria, list filters, and single-key decisions. Each decision
  is written to `screening.csv` with the reviewer's initials and to
  `decisions.jsonl` with `source: human-review`.
- **AI assist by copy and paste.** The prompt is copied with a button and the
  reply is pasted into the app. The prompt and reply files are still written to
  the phase folder, and the reply goes through the same parser and the same
  `apply_decisions` path as the terminal app.
- **Live PRISMA counts** on the overview, from `srp.prisma`, with the residual
  warnings shown when the numbers do not balance.
- **Background tasks with a live log and cancel** for search, PDF download,
  citation verification, extraction-sheet build, figures and snowballing. One
  task runs at a time.
- **Screening the citation-snowball sheet in the app**, then merging it.
- **Browser mode** (`slr-ui --browser`) for systems with no native web view.
  It binds to 127.0.0.1, requires a per-session token, and checks the Host
  header.
- **Easy start.** `pip install slr-pipeline-ui` is the whole installation. The
  app offers a desktop shortcut on first run (also `slr-ui --shortcut`), the
  new-review form asks only for a topic and a contact email before you can
  search, and **Try the example review** opens a practice review from 21
  bundled records without touching the network.
- Stages that contact outside services refuse to start without a contact email.
- **Workspace folder** (default `Documents/SLR Pipeline`) holding `runs/` and
  `.env`, chosen in the app; light and dark themes.
- `NOTICE`, listing what comes from slr-pipeline and what is new.
- Tests for the desktop service and the browser-mode server
  (`tests/test_desktop_*.py`).

### Changed

- The distribution is named `slr-pipeline-ui`. It contains the pipeline, so it
  replaces `slr-pipeline` in an environment rather than sitting next to it.
- **Re-running a phase's search from the desktop app starts a blank screening
  sheet**, and keeps the previous one as `screening.before-rerun-<time>.csv`.
  `screen.py` carries decisions over by row id when a sheet already exists;
  after a new search the same id can belong to a different paper, so carrying
  them over would attach a decision to a record it was never made for. (The
  terminal app's re-run path is unchanged.)
- **Rebuilding the merged set from the desktop app keeps full-text decisions**
  for studies still in the set, and keeps merged snowball rows. Previously a
  rebuild returned them to blank.
- **Rebuilding the extraction sheet from the desktop app keeps values already
  entered**, matched by study id.
- A later phase's re-run keeps the expanded query chosen at the previous gate
  instead of falling back to the base query.
- The `tool_version` provenance event now records the interface (`desktop` or
  `terminal`) and the slr-pipeline release this build is based on, and
  `PROVENANCE.md` prints that line.
- The update check and the links printed by the terminal app point at this
  repository.
- `LICENSE.txt` and `LICENSE-docs` carry this project's copyright line next to
  the original author's, which is retained. `CITATION.cff` cites this project
  and lists slr-pipeline under `references`.


## [1.3.4] - 2026-11-25

### Changed

- Documentation only; no code changes. The README installation section
  now presents the PyPI release as the primary install route
  (`pipx install slr-pipeline`), with installation from GitHub kept as
  the alternative for the latest code, and the upgrade guidance now
  distinguishes PyPI installs from git installs. This release exists so
  that the project page on PyPI carries the corrected README, which
  PyPI freezes into each release at upload time.
- The README license link now points at `LICENSE.txt`, the file's name
  since the 1.3.1 restructure.

## [1.3.3] - 2026-11-25

### Changed

- The package distribution is renamed from `systematic-review-pipeline` to
  `slr-pipeline`, matching the repository and project name. The `slr`
  command is unchanged. An existing pipx install under the old name keeps
  working but will not receive this or later versions through
  `pipx upgrade`; reinstall once: `pipx uninstall systematic-review-pipeline`,
  then `pipx install git+https://github.com/nayeem-hossain/slr-pipeline.git`.

## [1.3.2] - 2026-11-25

### Removed

- The experimental web interface (the `server/` backend and `web/` frontend, its Dockerfile, and its tests) is removed from the distributed package. This release covers the command-line pipeline only; the web interface continues in private development.

## [1.3.1] - 2026-11-24

### Changed

- Repository restructured to a `src/` layout: the `srp` package, the stage
  scripts and `slr.py` now live under `src/`. Direct-run commands move with
  them (for example `python src/slr.py` and `python src/scripts/search.py`).
- `LICENSE` renamed to `LICENSE.txt`; packaging metadata updated to match.

### Added

- `CITATION.cff`, so the software can be cited directly from the repository.

### Fixed

- The update check pointed at the repository's previous name; it now uses
  the current `slr-pipeline` address for both the releases page and the
  changelog.

## [1.3.0] - 2026-11-17

### Fixed

- `verify_citations.py` sent each DOI to Crossref exactly as it appeared in
  the input, so a DOI copied in doi.org-URL form 404'd and a genuine citation
  was reported as likely fabricated. DOIs are now normalized through the
  pipeline's shared `srp.normalize` before lookup, URL-encoded into the
  request path, and sent with a mailto User-Agent for Crossref's polite
  pool. The title check now uses `token_sort_ratio`: a claimed title that is
  merely a subset of the real title no longer scores a perfect 100.
- `dedup.py` recorded the merge method only against the later row of each
  compared pair; the earlier row, when it was not the canonical survivor,
  was labelled `doi_exact` even when no DOI comparison had touched it. The
  detected method is now recorded for both rows of a pair, the fallback
  label no longer claims a DOI match that never happened, and a candidates
  file missing a required column (`id`, `doi`, `title`) fails with a clear
  message instead of a `KeyError`.
- `srp/agreement.py` matched two reviewers' sheets on the positional record
  id, which is renumbered per run -- the same study could be missed and
  different studies compared. Rows are now matched on the record key
  (normalized DOI, else normalized title), falling back to the sheet id only
  for rows with neither; conflicts are still reported under reviewer A's
  own record id for reconciliation.
- `srp/prisma.py` counted a record re-found by a later phase's search --
  after an earlier phase had already decided it -- as screened and
  permanently undecided, because the guided workflow never presents it for
  screening again. Such records are now counted as duplicates removed
  before screening (reported separately as `cross_phase_duplicates`), so
  the PRISMA flow balances for multi-phase runs.

### Changed

- The GitHub repository was renamed to `slr-pipeline`; the project URLs in
  `pyproject.toml` and the README's install and release links point at the
  new address (the old one redirects). The distribution name is unchanged,
  so existing pip/pipx installs upgrade in place.


## [1.2.4] - 2026-08-13

### Fixed

- PROVENANCE.md never showed the tool version anywhere except buried inside
  the raw Search & processing log table -- and a review worked on across an
  upgrade logs a `tool_version` event on every resume, so a reader had to
  find and compare several log rows themselves to work out which version
  actually produced the file. The Configuration section now has a single
  **Tool version:** line naming the latest, and names any earlier version(s)
  the review was also worked on under if it changed mid-review.
- The reporting-bias-assessment wizard prompt (PRISMA item 21, only asked if
  you say the review will meta-analyze) explained the PRISMA angle but never
  explained what a reporting-bias assessment or funnel plot actually checks
  for in plain terms -- added a hint explaining the concept (published
  studies can be a biased sample of what was actually found; a funnel plot
  is how that's checked) before asking what method you'll use.

## [1.2.3] - 2026-08-13

### Fixed

- **Critical, pip/pipx installs specifically**: every stage script
  (search.py, dedup.py, screen.py, download.py, and others) was launched
  with its working directory forced to wherever `slr.py` itself is
  installed, rather than the directory the user actually ran `slr` from.
  For a pip/pipx install that's deep inside site-packages, nowhere near the
  run folder -- so every `--out`/`--in` path (all relative, e.g.
  `runs/<id>/phase_1/candidates.csv`) resolved against the wrong directory:
  the script's real output silently landed inside the installed package
  instead of the run folder, while `state.json`/`config.json` (written
  in-process, not via a subprocess) correctly landed in the real run
  folder. The tool's own post-search re-read of `candidates.csv` (used to
  compute the hit count recorded in `state.json`) then ALSO looked in the
  wrong place and found nothing -- recording a false zero-hit result even
  when the search itself had actually succeeded. This is almost certainly
  the real explanation for early reports of a run coming back with 0 hits
  and an empty phase folder despite `state.json` claiming success -- not a
  network issue. Unaffected for a git-clone checkout run as `python
  slr.py` from the repo root, since the install directory and the run
  directory happened to coincide there.

## [1.2.2] - 2026-08-13

### Fixed

- "Re-run a phase's search" stopped after search/dedup/prescreen, clearing
  the phase's AI-assist/review-gate markers but never actually continuing
  into them -- leaving a freshly re-populated screening.csv with nothing in
  the consolidation menu able to screen it. It now continues through
  AI-assist TA screening and the human review gate too, the same sequence a
  normal phase run goes through, since the consolidation menu has no other
  action that reaches those steps.

## [1.2.1] - 2026-08-13

### Fixed

- All "run this to update" guidance (the startup nag, the on-demand "Check
  for updates" action, and the README) now says
  `pipx upgrade --force systematic-review-pipeline`. Installing from
  `git+https://...` rebuilds the wheel from source on every upgrade, and the
  Windows launcher `pipx upgrade` generates for `slr.exe` comes out
  byte-different almost every time even when nothing meaningful changed --
  pipx's own shim-safety-check (protecting a shim it doesn't recognize as
  its own) then refuses to touch the PATH launcher, silently leaving the old
  version running. `--force` tells pipx to overwrite it as part of the same
  upgrade, instead of requiring a separate `pipx reinstall`.

## [1.2.0] - 2026-08-13

### Added

- "Re-run a phase's search (with or without changes)" consolidation-menu
  action -- the fix half of "Diagnose this run": re-runs search + dedup +
  prescreen for one phase, either with the current settings or after
  editing mailto/year range/max-per-source/sources first, without
  abandoning the run and starting over. Warns and requires confirmation
  before running, since it overwrites that phase's candidates/dedup/
  screening files and clears any now-stale downstream screening decisions.

### Fixed

- Every table this tool renders (the consolidation-menu legend, the
  diagnose-run funnel, the API-key list) drew no line between rows, making
  adjacent rows hard to tell apart at a glance -- added row separators.

## [1.1.0] - 2026-08-13

### Fixed

- `slr.py` never called `load_dotenv()` -- `.env`-based API key auto-detection
  was silently non-functional for the entire guided TUI, on both a git-clone
  checkout and a `pipx` install, contradicting `.env.example`'s own
  documented claim that it loads automatically.
- `.env`'s default path resolved relative to wherever `srp/env.py` itself was
  installed, rather than the current working directory -- correct by
  accident for a git clone (whose documented workflow already puts you at
  the repo root), but broken for a `pipx` install, where that path landed
  inside `pipx`'s internal venv, nowhere a user would ever find or edit it.
  It now resolves against the current working directory, matching wherever
  `slr` was actually run from.
- The setup wizard's inclusion/exclusion-criteria prompts, and the API-key
  prompt's "[detected in .env]" message, embedded a multi-line example
  directly in the prompt text with no trailing newline, so questionary
  rendered the input cursor in the wrong place on screen.
- Two checkbox prompts (critical-appraisal instrument selection, MMAT design
  selection) gave no indication that Space toggles a choice and Enter
  confirms -- the other checkboxes in the wizard already said so.

### Added

- The startup banner now always shows the running version, and the update
  check leaves a visible trace either way -- a dim confirmation when up to
  date, a nag only when a real newer release exists -- instead of staying
  silent whenever there was nothing to complain about.
- "Diagnose this run" consolidation-menu action: a per-phase funnel of
  search/dedup/prescreen/review-gate counts, flagging the first stage that
  returned zero and any stage marked "done" whose output file isn't actually
  on disk -- the two symptoms a review that came back empty for no visible
  reason actually presents as.
- "Manage API keys" consolidation-menu action: shows the `.env` path
  actually in use, and adds/updates or deletes individual keys (or all of
  them) without hand-editing the file or knowing where `pipx` put anything.
- Every consolidation-menu action now has a one-line description, shown
  once before the menu prompt, instead of a bare list of labels.
- The setup wizard's worked examples (topic, keyword blocks, inclusion/
  exclusion criteria) now use a generic, clearly-labeled illustrative
  example (pair programming vs. code quality) instead of this project's own
  ML-IDS research topic, so they read as an example rather than a hint about
  what to search for.

## [1.0.1] - 2026-08-13

### Fixed

- `pyproject.toml` declared no `license` metadata, even though the package
  is now really `pip`/`pipx`-installable -- added (`MIT`, with `LICENSE` and
  `LICENSE-docs` both bundled into the wheel).

## [1.0.0] - 2026-08-13

First tagged release. No earlier version was ever tagged or distributed, so
prior development is summarized thematically below rather than reconstructed
commit-by-commit.

### Added

- Core pipeline: search -> dedup -> screen -> download -> verify-citations ->
  extract, plus the PRISMA 2020 flow diagram and quality-/venue-tier figures.
- Search sources: OpenAlex, Semantic Scholar, Crossref, arXiv, and Unpaywall
  (no key required); IEEE, Scopus (with institutional-token support for
  off-campus use), Springer Nature, PubMed, DOAJ, and CORE (each optionally
  keyed, with rate limits sourced from each provider's own documentation);
  Web of Science Expanded API as a further optional source.
- Guided interactive TUI (`slr.py`) with review-gated, multi-phase snowball
  search, resumable via saved per-stage checkpoints.
- Paste-and-parse AI-assist screening (`scripts/assist.py`) -- no API key
  required, works with any web chatbot -- with per-batch progress reporting
  (batch N of M, records remaining) in both the CLI and the guided loop.
- An always-on provenance system: an append-only run manifest auto-rendered
  into a human-readable `PROVENANCE.md`.
- BibTeX/RIS reference export.
- A field-driven critical-appraisal instrument registry (Cochrane RoB 2,
  ROBINS-I, QUADAS-2, Dyba & Dingsoyr, CASP, JBI, MMAT, AMSTAR 2, ROBIS,
  GRADE/GRADE-CERQual, and others), plus a fillable review-level
  self-appraisal checklist generator.
- Real backward/forward citation snowballing (Wohlin 2014) and auto-drafted
  search-methods paragraphs generated from the pipeline's own recorded
  search strategy.
- Full-text screening workflow and inter-rater agreement (Cohen's kappa).
- A guided extraction-record editor (venue tier, R/A/T/C quality rubric,
  quality tier, and every other extraction field) with an auto-computed
  quality-tier formula: a hard gate on Rigor/Threat-model-completeness plus
  graded scoring on Artifact-availability/Currency, so two reviewers scoring
  the same four ratings always land on the same tier.
- A shared multi-phase PRISMA-count module (`srp/prisma.py`), used by both
  the guided TUI and a new `figures.py --run-dir` standalone mode.
- `pipx`/`pip`-installable packaging (`slr` console command via
  `[project.scripts]`, dependencies resolved automatically) alongside the
  existing git-clone workflow, which remains fully supported.
- A non-blocking update check: a one-line startup notice when a newer
  release exists, plus an on-demand "Check for updates" consolidation-menu
  action that always reports a result. Never auto-updates or blocks.

### Fixed

- A corrupt/undecodable CSV could crash the guided TUI with a raw traceback
  instead of a clean, actionable message.
- AI-assist screening silently fell back to an unoperationalized "plausibly
  relevant" judgement when eligibility criteria were blank; it now refuses
  to run that way unless explicitly overridden.
- Full-text screening could receive an invalid "maybe" (PRISMA's full-text
  stage is terminal, so a stray maybe was previously dropped silently from
  the flow-diagram counts instead of being refused).
- The AI-assist reply parser could be defeated by markdown decorations a
  chatbot added despite being told not to (bullets, bold, table rows), and
  could corrupt phase/snowball-namespaced ids.
- The review gate reported only an aggregate flip count after writing,
  rather than previewing which specific record would flip which way first.
- `figures.py` run standalone silently under-counted PRISMA totals -- and
  read full-text decisions from the wrong file entirely -- on any review
  with more than one search phase.
- Dedup kept whichever duplicate record was seen first, even when a
  different duplicate of the same study actually carried a usable abstract.
- The review gate and full-text screening could be marked "done" while
  records remained undecided, letting a phase silently advance with
  unaccounted-for records still outstanding.
- Scopus's 401/403 handling confidently blamed "COMPLETE-view entitlement"
  on every refusal, even when the real cause was an off-campus request with
  no `SCOPUS_INSTTOKEN` set.

### Changed

- Normalization and decision-ingestion logic (id/DOI/title normalization,
  Cohen's kappa, `.env` loading, AI-decision ingestion) consolidated into
  shared `srp/` modules, replacing several previously-duplicated
  implementations that had drifted from each other.

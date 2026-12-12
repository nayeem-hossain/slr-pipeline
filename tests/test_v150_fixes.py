"""v1.5.0 evaluation-driven fixes (RQ2/RQ3/RQ4 findings, 2026-12-12).

Each class pins one measured defect:
1. dedup scalability (surname blocking, exact-equivalent decisions)
2. atomic screening-sheet/state writes (crash cannot truncate decisions)
3. TUI hand-screening decisions reach decisions.jsonl (GUI parity)
4. subtitle-dropped titles merge in dedup
5. malformed source record cannot crash the whole search
6. cancelled/failed GUI job leaves a provenance event
"""
import io
import json
import os
import time

import pandas as pd
import pytest
from rich.console import Console

import slr
from conftest import make_candidates
import dedup as dedup_mod
from dedup import dedup, records_match
from srp.config import ReviewConfig
from srp.provenance import Provenance
from srp.state import RunState


# --- 4. subtitle-aware dedup -------------------------------------------------

class TestSubtitleDedup:
    FULL = ("Federated Learning for Intrusion Detection in IoT Networks: "
            "A Comprehensive Survey of Methods and Challenges")
    MAIN = "Federated Learning for Intrusion Detection in IoT Networks"

    def test_subtitle_dropped_merges(self):
        assert records_match(self.FULL, self.MAIN,
                             "Jane Smith", "Smith, Jane", 92) is not None

    def test_subtitle_dropped_merges_either_direction(self):
        assert records_match(self.MAIN, self.FULL,
                             "Jane Smith", "Jane Smith", 92) is not None

    def test_different_subtitles_do_not_merge(self):
        other = ("Federated Learning for Intrusion Detection in IoT Networks: "
                 "An Experimental Evaluation on Real Traffic")
        assert records_match(self.FULL, other,
                             "Jane Smith", "Jane Smith", 92) is None

    def test_subtitle_drop_still_needs_shared_surname(self):
        assert records_match(self.FULL, self.MAIN,
                             "Jane Smith", "John Doe", 92) is None

    def test_short_generic_main_title_does_not_merge(self):
        assert records_match("Introduction: A Survey of Everything in Computing",
                             "Introduction", "Jane Smith", "Jane Smith", 92) is None

    def test_dedup_end_to_end_subtitle(self):
        df = make_candidates([
            (1, self.FULL, "Jane Smith", "10.1/a", 2024),
            (2, self.MAIN, "Jane Smith", "10.2/b", 2023),
            (3, "Quantum Key Distribution for Satellite Links",
             "Jane Smith", "10.3/c", 2024),
        ])
        out = dedup(df)
        assert out["duplicate_of"].notna().sum() == 1


# --- 1. dedup blocking: same decisions, near-linear --------------------------

class TestDedupBlocking:
    def test_blocking_preserves_decisions_on_mixed_corpus(self):
        rows = []
        for i in range(300):
            rows.append((i + 1, f"Alpha{i} Bravo{i} Charlie{i} Delta{i} Echo{i}",
                         f"Author Sur{chr(97 + i % 26)}{chr(97 + (i // 26) % 26)}name", f"10.1/{i}", 2024))
        # planted duplicates: same DOI, cross-DOI same title, subtitle drop
        rows.append((301, "Alpha5 Bravo5 Charlie5 Delta5 Echo5",
                     "Author Surfaname", "10.1/5", 2024))
        rows.append((302, "Alpha7 Bravo7 Charlie7 Delta7 Echo7",
                     "Author Surhaname", "10.9/other", 2023))
        rows.append((303, "Deep Nets for Traffic Analysis: A Long Subtitle Here",
                     "Jane Smith", "10.1/x", 2024))
        rows.append((304, "Deep Nets for Traffic Analysis",
                     "Jane Smith", "10.2/y", 2023))
        out = dedup(make_candidates(rows))
        dup_ids = set(out.loc[out["duplicate_of"].notna(), "id"])
        assert dup_ids == {301, 302, 304}

    def test_dedup_scales_to_20000_records(self):
        def surname(i):  # distinct alphabetic surnames, ~10 records each
            n, out = i % 2000, ""
            for _ in range(3):
                out += chr(ord("a") + n % 26)
                n //= 26
            return "Sur" + out
        rows = [(i + 1, f"Investigation {i} into System {i % 500} Behaviour Patterns",
                 f"First {surname(i)}", f"10.1/{i}", 2024)
                for i in range(20000)]
        start = time.time()
        out = dedup(make_candidates(rows))
        elapsed = time.time() - start
        assert len(out) == 20000
        # v1.4.1 projected ~1 hour here; blocking must be minutes at worst.
        assert elapsed < 120, f"dedup of 20k took {elapsed:.1f}s"


    def test_cdist_path_decides_identically(self, monkeypatch):
        def word(i, salt):
            n, out = i * 7 + salt, ""
            for _ in range(4):
                out += chr(ord("a") + n % 26)
                n //= 26
            return out
        rows = []
        for i in range(400):
            rows.append((i + 1,
                         f"{word(i,1)} {word(i,2)} {word(i,3)}: {word(i,4)} {word(i,5)}",
                         "Jane Smith", f"10.1/{i}", 2024))
        rows.append((401, f"{word(3,1)} {word(3,2)} {word(3,3)}",
                     "Jane Smith", "10.2/z", 2023))
        rows.append((402, f"{word(4,1)} {word(4,2)} {word(4,3)}: {word(4,4)} {word(4,5)}",
                     "Jane Smith", "10.2/y", 2023))
        df = make_candidates(rows)
        normal = dedup(df)
        monkeypatch.setattr(dedup_mod, "CDIST_PAIR_LIMIT", 0)
        fast = dedup(df)
        assert list(normal["duplicate_of"].astype(str)) == \
            list(fast["duplicate_of"].astype(str))
        assert list(normal["dedup_method"].astype(str)) == \
            list(fast["dedup_method"].astype(str))
        assert normal["duplicate_of"].notna().sum() == 2


# --- 2. atomic writes ---------------------------------------------------------

class TestAtomicWrites:
    def test_atomic_csv_round_trip_and_no_litter(self, tmp_path):
        from srp.io import atomic_write_csv
        path = tmp_path / "screening.csv"
        atomic_write_csv(pd.DataFrame({"id": [1], "ta_decision": ["include"]}), path)
        assert pd.read_csv(path).loc[0, "ta_decision"] == "include"
        assert [p.name for p in tmp_path.iterdir()] == ["screening.csv"]

    def test_failed_replace_leaves_original_intact(self, tmp_path, monkeypatch):
        from srp import io as srp_io
        path = tmp_path / "screening.csv"
        path.write_text("id,ta_decision\n1,include\n", encoding="utf-8")

        def boom(src, dst):
            raise OSError("simulated crash at rename")
        monkeypatch.setattr(srp_io.os, "replace", boom)
        with pytest.raises(OSError):
            srp_io.atomic_write_csv(
                pd.DataFrame({"id": [1], "ta_decision": ["exclude"]}), path)
        assert "include" in path.read_text(encoding="utf-8")
        assert [p.name for p in tmp_path.iterdir()] == ["screening.csv"]

    def test_screen_sheet_regeneration_is_atomic(self, tmp_path, monkeypatch):
        import screen as screen_mod
        dedup_csv = tmp_path / "candidates_dedup.csv"
        pd.DataFrame({
            "id": [1, 2], "title": ["A", "B"], "year": [2024, 2024],
            "venue": ["V", "V"], "doi": ["", ""], "abstract": ["", ""],
            "source": ["openalex"] * 2, "duplicate_of": [None, None],
        }).to_csv(dedup_csv, index=False)
        out = tmp_path / "screening.csv"
        out.write_text("id,title,ta_decision\n1,A,include\n2,B,exclude\n",
                       encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["screen.py", "--in", str(dedup_csv),
                                         "--out", str(out)])
        assert screen_mod.main() == 0
        sheet = pd.read_csv(out)
        assert list(sheet["ta_decision"]) == ["include", "exclude"]


# --- 3. TUI hand decisions logged at the gate --------------------------------

class TestTuiHandDecisionLogging:
    def _setup(self, tmp_path, rows):
        cfg = ReviewConfig(topic="t", mailto="a@b.c", reviewer="NH")
        st = RunState.create(tmp_path, "run1", cfg.to_dict())
        prov = Provenance(st.run_dir / "provenance.jsonl")
        pdir = tmp_path / "phase_1"
        pdir.mkdir()
        pd.DataFrame(rows).to_csv(pdir / "screening.csv", index=False)
        return cfg, st, prov, pdir

    def _blank_prompts(self, monkeypatch):
        fake = lambda answer: type("F", (), {"ask": lambda self: answer})()
        monkeypatch.setattr(slr.questionary, "text",
                            lambda prompt, default="": fake(""))
        monkeypatch.setattr(slr.questionary, "confirm",
                            lambda *a, **kw: fake(True))

    def test_hand_decisions_logged_like_gui(self, tmp_path, monkeypatch):
        cfg, st, prov, pdir = self._setup(tmp_path, {
            "id": [1, 2, 3], "title": ["A", "B", "C"], "doi": ["", "", ""],
            "year": [2024] * 3, "venue": ["V"] * 3,
            "ta_decision": ["include", "exclude", "maybe"],
            "ta_reason": ["", "off topic", ""], "reviewer": ["NH", "NH", ""],
        })
        self._blank_prompts(monkeypatch)
        slr.run_review_gate(st, cfg, prov, 1, pdir, Console(file=io.StringIO()))
        entries = st.decisions()
        assert len(entries) == 3
        assert {e["decision"] for e in entries} == {"include", "exclude", "maybe"}
        assert all(e["stage"] == "ta" and e["phase"] == 1 for e in entries)
        assert [e for e in entries if e["decision"] == "exclude"][0]["reason"] == "off topic"

    def test_gate_rerun_does_not_double_log(self, tmp_path, monkeypatch):
        cfg, st, prov, pdir = self._setup(tmp_path, {
            "id": [1, 2], "title": ["A", "B"], "doi": ["", ""],
            "year": [2024] * 2, "venue": ["V"] * 2,
            "ta_decision": ["include", "exclude"],
            "ta_reason": ["", ""], "reviewer": ["NH", "NH"],
        })
        self._blank_prompts(monkeypatch)
        console = Console(file=io.StringIO())
        slr.run_review_gate(st, cfg, prov, 1, pdir, console)
        slr.run_review_gate(st, cfg, prov, 1, pdir, console)
        assert len(st.decisions()) == 2

    def test_ai_decisions_not_relogged_as_hand(self, tmp_path, monkeypatch):
        cfg, st, prov, pdir = self._setup(tmp_path, {
            "id": [1, 2], "title": ["A", "B"], "doi": ["", ""],
            "year": [2024] * 2, "venue": ["V"] * 2,
            "ta_decision": ["include", "exclude"],
            "ta_reason": ["", ""], "reviewer": ["ai-assisted", "NH"],
        })
        # the AI decision was already logged by apply_decisions when parsed
        from srp.normalize import record_key
        st.record_decision(record_key=record_key("", "A"), id=1,
                           decision="include", stage="ta", phase=1,
                           source="manual-paste", title="A")
        self._blank_prompts(monkeypatch)
        slr.run_review_gate(st, cfg, prov, 1, pdir, Console(file=io.StringIO()))
        entries = st.decisions()
        assert len(entries) == 2
        assert {e["source"] for e in entries} == {"manual-paste", "human-review"}


# --- 5. malformed source record ----------------------------------------------

class TestMalformedSourceRecord:
    def test_openalex_authorship_without_author_object(self, monkeypatch):
        import search as search_mod

        class Resp:
            status_code = 200
            def json(self):
                return {"meta": {"count": 2}, "results": [
                    {"title": "Good Paper", "doi": "10.1/a",
                     "publication_year": 2024,
                     "authorships": [{"author": {"display_name": "Jane Smith"}}],
                     "primary_location": {"source": {"display_name": "V"}},
                     "abstract_inverted_index": None},
                    {"title": "Bad Authorship Paper", "doi": "10.1/b",
                     "publication_year": 2024,
                     "authorships": [{"institutions": []}],
                     "primary_location": None,
                     "abstract_inverted_index": None},
                ]}
        monkeypatch.setattr(search_mod, "_request", lambda *a, **kw: Resp())
        report = search_mod.SourceReport(source="openalex")
        found = search_mod.search_openalex("q", 2020, 2026, "a@b.c", 10, report)
        assert [c.title for c in found] == ["Good Paper", "Bad Authorship Paper"]
        assert found[0].authors == "Jane Smith"
        assert found[1].authors == ""

    def test_one_bad_source_does_not_lose_the_search(self, tmp_path, monkeypatch):
        import search as search_mod

        def bad_runner():
            raise KeyError("author")
        good = search_mod.Candidate(
            source="crossref", title="Kept Paper", authors="Jane Smith",
            year=2024, venue="V", doi="10.1/a", url="", abstract="")
        monkeypatch.setattr(search_mod, "build_runners", lambda args, reports: {
            "openalex": bad_runner, "crossref": lambda: [good]})
        out = tmp_path / "candidates.csv"
        monkeypatch.setattr("sys.argv", [
            "search.py", "--query", "q", "--year-from", "2020",
            "--year-to", "2026", "--mailto", "a@b.c",
            "--sources", "openalex,crossref", "--out", str(out)])
        assert search_mod.main() == 0
        assert list(pd.read_csv(out)["title"]) == ["Kept Paper"]
        strategy = pd.read_csv(tmp_path / "candidates_search_strategy.csv")
        status = dict(zip(strategy["source"], strategy["status"]))
        assert status["openalex"] == "failed"
        assert status["crossref"] != "failed"


# --- 6. cancelled/failed GUI job provenance -----------------------------------

class TestJobProvenanceEvents:
    def _service_with_run(self, tmp_path):
        from slr_desktop.service import ReviewService
        svc = ReviewService(tmp_path)
        cfg = ReviewConfig(topic="t", mailto="a@b.c")
        st = RunState.create(svc.runs_dir, "run1", cfg.to_dict())
        return svc, st

    def _wait(self, svc, job_id):
        for _ in range(200):
            status = svc.jobs.status(job_id)
            if status["status"] != "running":
                return status
            time.sleep(0.02)
        raise AssertionError("job never finished")

    def test_cancelled_job_logs_provenance(self, tmp_path):
        from slr_desktop.jobs import JobCancelled
        svc, st = self._service_with_run(tmp_path)

        def task(ctx):
            raise JobCancelled()
        job = svc._start_job("Phase 1: search", task, "run1")
        assert self._wait(svc, job.id)["status"] == "cancelled"
        events = Provenance(st.run_dir / "provenance.jsonl").events()
        cancelled = [e for e in events if e["event"] == "job_cancelled"]
        assert cancelled and cancelled[0]["job"] == "Phase 1: search"

    def test_failed_job_logs_provenance(self, tmp_path):
        svc, st = self._service_with_run(tmp_path)

        def task(ctx):
            raise RuntimeError("boom")
        job = svc._start_job("Download PDFs", task, "run1")
        assert self._wait(svc, job.id)["status"] == "failed"
        events = Provenance(st.run_dir / "provenance.jsonl").events()
        failed = [e for e in events if e["event"] == "job_failed"]
        assert failed and "boom" in failed[0]["error"]

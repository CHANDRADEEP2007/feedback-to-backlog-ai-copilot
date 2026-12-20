import copy
import json
import sys
from dataclasses import replace

import pytest

from eval.lab import main
from src.config import Settings
from src.database import BacklogDatabase
from src.dedup import DuplicateMatch
from src.evaluation import _evaluate_dedup, run_evaluation
from src.pipeline import process_row
from src.release_eval import benchmark, calibrate, compare, outcomes, queue, read_csv


@pytest.fixture
def settings():
    return Settings(gemini_api_key="", gold_set_path="eval/gold_set.csv", dedup_threshold=85,
                    semantic_dedup_enabled=False, eval_release="trial")


def test_wrong_target_is_a_false_link_and_a_miss():
    rows = [{"duplicate_group": x, "expected_issue": x} for x in "aba"]
    metrics = _evaluate_dedup(rows, lambda _, b: DuplicateMatch(2, "b", 91) if len(b) == 2 else None)
    assert (metrics.true_positives, metrics.false_positives, metrics.false_negatives) == (0, 1, 1)


def test_trace_replay_and_gate(settings):
    base = benchmark(settings, "base")
    assert len(base["traces"]) == 40
    assert base["metrics"] == dict(extraction=1, precision=1, recall=5/15)
    assert compare(base, benchmark(settings, "same"))["passed"]
    strict = benchmark(replace(settings, dedup_threshold=95), "strict")
    result = compare(base, strict)
    assert result["metric_drops"] == ["recall"]
    assert len(result["regressions"]) == 2
    assert strict["traces"][5]["nearest"] == 5
    assert 94 < strict["traces"][5]["similarity"] < 95
    assert strict["traces"][5]["linked"] is None
    strict["traces"].pop()
    with pytest.raises(ValueError):
        compare(base, strict)


def test_gate_catches_hidden_regression(settings):
    base = benchmark(settings, "a")
    new = copy.deepcopy(base)
    new["release"] = "b"
    new["traces"][0]["failures"].append("category")
    assert not compare(base, new)["passed"]
    for key in ("judge", "rubric", "dataset"):
        with pytest.raises(ValueError):
            compare(base, dict(new, **{key: "changed"}))


@pytest.mark.parametrize("score", [True, 5, -1, "4", 1.5, None])
def test_judge_rejects_invalid_scores(settings, score):
    with pytest.raises(ValueError, match="Invalid judge"):
        benchmark(settings, "trial", grader=lambda _: dict(score=score, reason="example"))


def test_no_silent_local_substitution(settings):
    with pytest.raises(ValueError):
        benchmark(settings, "a", model="hosted")
    with pytest.raises(ValueError):
        benchmark(settings, "a", judge_model="hosted")
    with pytest.raises(ValueError):
        run_evaluation(settings, True)


def test_provider_contract_and_blind_queue(settings, monkeypatch, tmp_path):
    from google import genai

    class Fake:
        def __init__(self, **kwargs):
            self.models = self
        def generate_content(self, model, contents, config):
            assert model == "test-judge"
            assert config["response_mime_type"] == "application/json"
            assert "expected_issue" not in json.loads(contents)["ticket"]
            return type("Reply", (), {"text": '{"score":4,"reason":"grounded"}'})()

    monkeypatch.setattr(genai, "Client", Fake)
    run = benchmark(replace(settings, gemini_api_key="stub"), "trial", judge_model="test-judge")
    assert run["metrics"]["judge_mean"] == 4
    run["traces"][0]["candidate"]["issue"] = "=1+2"
    dest = tmp_path / "ballot.csv"
    queue(run, dest)
    sheet = read_csv(dest)
    assert len(sheet) == 40 and sheet[0]["output"].startswith("'")
    assert {"score", "reason", "judge", "model"}.isdisjoint(sheet[0])
    with pytest.raises(FileExistsError):
        queue(run, dest)


def test_human_calibration_holdout_and_ties():
    # Groups divisible by three are held out. The held-out error must not move the cutoff.
    samples = [(1, 2, 0), (2, 3, 1), (3, 1, 0), (6, 2, 1)]
    run = {"traces": [dict(group=str(g), annotation_id=str(g), score=s) for g, s, _ in samples]}
    votes = [dict(annotation_id=str(g), reviewer=p, accept=str(y))
             for g, _, y in samples for p in ("one", "two")]
    report = calibrate(run, votes)
    assert report["threshold"] == 3 and report["holdout_agreement"] == 0.5
    assert report["disagreements"] == ["6"]
    with pytest.raises(ValueError):
        calibrate(run, votes + [votes[0]])
    with pytest.raises(ValueError):
        calibrate(run, [dict(votes[0], annotation_id="stale")])
    votes[0]["accept"] = "1"
    assert calibrate(run, votes)["unresolved"] == ["1"]
    assert calibrate(run, votes + [dict(votes[1], reviewer="three")])["status"] == "complete"


def test_review_roundtrip(settings, tmp_path):
    db = BacklogDatabase(tmp_path / "trial.db")
    rows = read_csv(settings.gold_set_path)
    assert process_row(rows[0], db, settings) == "created"
    assert process_row(rows[1], db, replace(settings, eval_release="other")) == "duplicate"
    assert db.pending_release(1) == "trial"
    with pytest.raises(ValueError):
        db.review_extraction(1, True, float("nan"))
    db.review_extraction(1, False, 22)
    with pytest.raises(ValueError):
        db.review_extraction(1, True, 0)
    assert db.pending_release(1) is None
    events = [{k: str(v) for k, v in dict(r).items()} for r in db.review_events()]
    assert not {"issue", "body", "subject", "reviewer"} & events[0].keys()
    runs = [benchmark(settings, "trial"), benchmark(settings, "other")]
    result = outcomes(runs, events)
    assert result["trial"]["median_edit_seconds"] == 22
    assert result["trial"]["acceptance"] == 0
    assert result["other"]["acceptance"] is None
    for bad in (events * 2, [dict(events[0], release="missing")],
                [dict(events[0], edit_seconds="-1")], [dict(events[0], accepted="2")]):
        with pytest.raises(ValueError):
            outcomes(runs, bad)


def test_cli_gate(tmp_path, monkeypatch):
    def cli(*args):
        monkeypatch.setattr(sys, "argv", ["lab", *map(str, args)])
        return main()
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    assert cli("run", "a", a, "--threshold", 85) == 0
    assert cli("run", "b", b, "--threshold", 95) == 0
    assert cli("compare", a, b) == 1
    assert cli("queue", a, tmp_path / "votes.csv") == 0



def test_streamlit_review_and_export(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    root = Path(__file__).resolve().parents[1]
    path = tmp_path / "review.db"
    db = BacklogDatabase(path)
    settings = Settings(gemini_api_key="", eval_release="trial", dataset_path=root / "data/sample_tickets.csv")
    process_row(read_csv(root / "eval/gold_set.csv")[0], db, settings)
    monkeypatch.setattr("src.config.Settings", lambda: replace(settings, database_path=path))
    app = AppTest.from_file(str(root / "app.py"), default_timeout=30).run()
    assert not app.exception
    next(x for x in app.radio if x.label.startswith("Use the extracted")).set_value("Yes")
    next(x for x in app.number_input if x.label.startswith("Time spent")).set_value(0)
    next(x for x in app.button if x.label == "Record outcome").click().run()
    assert not app.exception
    assert db.review_events()[0]["accepted"] == 1
    assert len(app.get("download_button")) >= 1


def test_candidate_model_changes_propagate_to_matching(settings, monkeypatch):
    from src.extractor import ExtractedFeedback, extract_feedback

    def stub(row, key, model):
        assert key == "fake" and "expected_issue" not in row
        local = extract_feedback(row)
        issue = "unrelated" if model == "new" and row["subject"] == "Account portal offline" else local.issue
        return ExtractedFeedback(issue, local.category, local.source, "gemini")

    monkeypatch.setattr("src.release_eval.extract_feedback", stub)
    config = replace(settings, gemini_api_key="fake")
    baseline = benchmark(config, "a", "old")
    changed = benchmark(config, "b", "new")
    assert changed["traces"][1]["failures"] == ["issue", "missed_duplicate"]
    assert compare(baseline, changed)["metric_drops"] == ["extraction", "precision", "recall"]
    # The short output also spuriously matches "Search returns unrelated results".
    assert "wrong_target" in changed["traces"][16]["failures"]

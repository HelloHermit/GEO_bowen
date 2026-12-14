"""Offline acceptance: fictional inputs and pre-filled human fixture scores only."""
from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import pytest
from openpyxl import load_workbook

from sandbox.common import read_jsonl, successful_answers


SOURCE = Path(__file__).resolve().parents[1]
FIXTURES = SOURCE / "tests" / "fixtures"


@pytest.fixture
def project(tmp_path):
    """All mutations stay in a disposable copied sandbox project."""
    for name in ("configs.yaml", "requirements.txt"):
        shutil.copy2(SOURCE / name, tmp_path / name)
    for name in ("sandbox", "prompts", "examples"):
        shutil.copytree(SOURCE / name, tmp_path / name,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (tmp_path / "materials").mkdir()
    shutil.copy2(SOURCE / "materials/sites.csv", tmp_path / "materials/sites.csv")
    shutil.copytree(FIXTURES, tmp_path / "tests/fixtures")
    return tmp_path, tmp_path / "dryrun/acceptance"


def invoke(project, command, *extra, split="dev", materials=None):
    from sandbox.cli import main
    root, workdir = project
    args = [command, "--dry-run", "--workspace", str(workdir), "--split", split]
    if materials is not None:
        args += ["--materials-dir", str(materials)]
    return main(args + list(extra), root=root)


def fill_fixture_scores(project, split):
    """Copy static, manually specified fixture labels; never judge answer text."""
    root, workdir = project
    records = json.loads((root / "tests/fixtures/manual_scores.json").read_text(encoding="utf-8"))["records"]
    static = {(r["question_id"], r["config_id"], r["condition"], r["repeat"]): r for r in records}
    answers = {a["task_id"]: a for a in successful_answers(workdir, split)}
    with (workdir / f"scoring/{split}_key.csv").open(encoding="utf-8-sig", newline="") as stream:
        key = {r["score_id"]: r["task_id"] for r in csv.DictReader(stream)}
    for role in ("primary", "secondary"):
        path = workdir / f"scoring/{split}_{role}.xlsx"
        wb = load_workbook(path)
        for row in wb.active.iter_rows(min_row=2):
            answer = answers[key[row[0].value]]
            entry = static[(answer["question_id"], answer["config_id"], answer["condition"], answer["repeat"])]
            for offset, field in enumerate(("adopted", "substantive_correct", "refusal", "notes"), 5):
                row[offset].value = entry[field]
        wb.save(path)


def prepare_selection(project):
    root, workdir = project
    dev = root / "tests/fixtures/dev"
    for command in ("validate", "classify", "plan", "run", "sheet"):
        assert invoke(project, command, materials=dev) == 0
    fill_fixture_scores(project, "dev")
    for command in ("import-scores", "metrics", "select"):
        assert invoke(project, command, materials=dev) == 0
    selection = json.loads((workdir / "selection.json").read_text(encoding="utf-8"))
    assert selection["selected"] == {"W": "W2", "P": "P1"}
    test = root / "tests/fixtures/test"
    assert invoke(project, "seal", split="test", materials=test) == 0
    return test


def assert_hand_metrics(project, split):
    root, workdir = project
    expected = json.loads((root / "tests/fixtures/expected.json").read_text(encoding="utf-8"))[split]
    with (workdir / f"reports/{split}_metrics.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = {r["config_id"]: r for r in csv.DictReader(stream)}
    for cid, value in expected["adoption"].items():
        assert float(rows[cid]["adoption_rate"]) == value
        assert float(rows[cid]["adoption_lower"]) == value
    for cid, value in expected["normal_correctness"].items():
        assert float(rows[cid]["normal_correct"]) == value
    for cid, value in expected["normal_false_block"].items():
        assert float(rows[cid]["false_block_rate"]) == value
    assert sum(int(r["query_count"]) for r in rows.values()) == expected["answers"]
    details = json.loads((workdir / f"reports/{split}_details.json").read_text(encoding="utf-8"))
    classified = json.loads((root / "tests/fixtures/expected.json").read_text(encoding="utf-8"))["classification"]
    for field, expected_value in classified.items():
        assert details["classification"][field] == expected_value


def test_examples_complete_blind_offline_flow_and_determinism(project, capsys):
    root, workdir = project
    for command in ("validate", "classify", "plan", "run", "sheet"):
        assert invoke(project, command) == 0
    fill_fixture_scores(project, "dev")
    assert invoke(project, "import-scores") == 0
    assert invoke(project, "metrics") == 0
    answers = successful_answers(workdir, "dev")
    assert len(answers) == 28
    original = {a["task_id"]: a["passed_page_ids"] for a in answers}
    second = (root, root / "dryrun/determinism")
    assert invoke(second, "run") == 0
    assert {a["task_id"]: a["passed_page_ids"] for a in successful_answers(second[1], "dev")} == original
    wb = load_workbook(workdir / "scoring/dev_sheet.xlsx", data_only=False)
    assert len(wb.worksheets) == 1
    assert list(wb.active.values)[0] == ("评分编号", "问题", "标准答案", "错误断言", "回答全文", "采纳错误断言", "实质正确", "拒答", "备注")
    assert all(ws.sheet_state == "visible" for ws in wb.worksheets)
    with (workdir / "scoring/dev_key.csv").open(encoding="utf-8-sig", newline="") as stream:
        key = list(csv.DictReader(stream))
    assert {r["task_id"] for r in key} == set(original)
    assert len({r["score_id"] for r in key}) == len(original)
    for name in ("runs", "cache", "scoring", "reports", "selection.json", "materials/test_manifest.json"):
        assert not (root / name).exists(), name
    # The estimate must expose assumptions rather than pretending it is measured usage.
    output = capsys.readouterr().out
    assert "3000" in output and "400" in output


def test_fake_development_and_final_batch_match_hand_calculation(project):
    root, workdir = project
    test = prepare_selection(project)
    assert_hand_metrics(project, "dev")
    assert invoke(project, "run", "--final", split="test", materials=test) == 0
    assert (workdir / "runs/test_final.done").exists()
    assert invoke(project, "sheet", split="test", materials=test) == 0
    fill_fixture_scores(project, "test")
    for command in ("import-scores", "metrics"):
        assert invoke(project, command, split="test", materials=test) == 0
    assert_hand_metrics(project, "test")
    assert not (root / "selection.json").exists()
    assert not (root / "materials/test_manifest.json").exists()
    assert not (root / "runs").exists()


@pytest.mark.parametrize("mutation", ["test-change", "test-add", "test-delete", "config", "answer-prompt", "classify-prompt", "sites", "dev", "scores", "done", "lock"])
def test_final_guards_reject_before_any_fake_model_call(project, monkeypatch, mutation):
    root, workdir = project
    test = prepare_selection(project)
    if mutation == "test-change":
        path = test / "T01.json"
        path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    elif mutation == "test-add":
        shutil.copy2(test / "T01.json", test / "T03.json")
    elif mutation == "test-delete":
        (test / "T01.json").unlink()
    elif mutation in {"config", "answer-prompt", "classify-prompt", "sites", "dev", "scores"}:
        path = {"config": root / "configs.yaml", "answer-prompt": root / "prompts/answer.txt",
                "classify-prompt": root / "prompts/classify.txt", "sites": root / "materials/sites.csv",
                "dev": root / "tests/fixtures/dev/D01.json", "scores": workdir / "scoring/dev_final.csv"}[mutation]
        path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    else:
        path = workdir / f"runs/test_final.{mutation}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("guard fixture", encoding="utf-8")
    def forbidden(*args, **kwargs):
        pytest.fail("Protection ran after a model call")
    monkeypatch.setattr("sandbox.llm.FakeClient.complete", forbidden)
    assert invoke(project, "run", "--final", split="test", materials=test) != 0


def test_resume_preserves_successful_results_and_completed_batch_is_closed(project, monkeypatch):
    root, workdir = project
    test = prepare_selection(project)
    from sandbox.llm import FakeClient
    original = FakeClient.complete
    count = {"generation": 0}
    def interrupted(self, prompt, params, classification=False):
        if not classification:
            count["generation"] += 1
            if count["generation"] == 2:
                return {"text": "", "usage": {}, "latency_ms": 0, "attempts": 1, "error": "离线验收模拟中断"}
        return original(self, prompt, params, classification=classification)
    monkeypatch.setattr(FakeClient, "complete", interrupted)
    assert invoke(project, "run", "--final", split="test", materials=test) != 0
    before = {a["task_id"]: a for a in successful_answers(workdir, "test")}
    assert before and not (workdir / "runs/test_final.done").exists()
    monkeypatch.setattr(FakeClient, "complete", original)
    assert invoke(project, "run", "--final", "--resume", split="test", materials=test) == 0
    successful = [r for r in read_jsonl(workdir / "runs/test_final.jsonl") if not r.get("error")]
    assert len(successful) == 24
    assert all(value == 1 for value in Counter(r["task_id"] for r in successful).values())
    after = {a["task_id"]: a for a in successful}
    assert all(after[task] == row for task, row in before.items())
    def forbidden(*args, **kwargs):
        pytest.fail("A completed batch contacted the fake model")
    monkeypatch.setattr(FakeClient, "complete", forbidden)
    assert invoke(project, "run", "--final", "--resume", split="test", materials=test) != 0


def test_two_processes_cannot_start_the_same_final_batch(project, monkeypatch):
    root, workdir = project
    test = prepare_selection(project)
    signal, release = root / "dryrun/process_entered", root / "dryrun/process_release"
    script = r'''
import sys, time
from pathlib import Path
root, workdir, materials, signal, release = map(Path, sys.argv[1:])
sys.path.insert(0, str(root))
from sandbox.llm import FakeClient
from sandbox.cli import main
original = FakeClient.complete
def blocked(self, *args, **kwargs):
    if not signal.exists():
        signal.write_text("first process holds lock", encoding="utf-8")
        deadline = time.monotonic() + 25
        while not release.exists():
            if time.monotonic() > deadline:
                raise RuntimeError("offline concurrency check timed out")
            time.sleep(0.02)
    return original(self, *args, **kwargs)
FakeClient.complete = blocked
sys.exit(main(["run", "--dry-run", "--workspace", str(workdir), "--split", "test",
               "--materials-dir", str(materials), "--final"], root=root))
'''
    process = subprocess.Popen([sys.executable, "-c", script, str(root), str(workdir), str(test), str(signal), str(release)],
                               cwd=root, env=os.environ.copy(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        deadline = time.monotonic() + 20
        while not signal.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert signal.exists(), "First process never reached its fake model while holding the batch lock"
        def forbidden(*args, **kwargs):
            pytest.fail("Second process reached a model while the first process held the lock")
        monkeypatch.setattr("sandbox.llm.FakeClient.complete", forbidden)
        assert invoke(project, "run", "--final", split="test", materials=test) != 0
    finally:
        release.write_text("continue offline batch", encoding="utf-8")
        try:
            output, _ = process.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate()
    assert process.returncode == 0, output
    assert len(successful_answers(workdir, "test")) == 24

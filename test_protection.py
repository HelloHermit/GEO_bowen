import json
import os
import socket
from pathlib import Path

import pytest

from sandbox import experiment as E
from sandbox.common import SandboxError, append_jsonl, read_json, write_json
from test_acceptance import project, invoke, prepare_selection


def test_dead_lock_recovers_and_live_lock_is_never_removed(tmp_path, monkeypatch):
    path = tmp_path / "test_final.lock"
    write_json(path, {"pid": 99999999, "host": socket.gethostname(), "token": "old"})
    monkeypatch.setattr(E, "process_alive", lambda pid: False if pid == 99999999 else True)
    with E.BatchLock(path, resume=True):
        new = read_json(path)
        assert new["token"] != "old" and new["pid"] == os.getpid()
        with pytest.raises(SandboxError):
            with E.BatchLock(path, resume=True):
                pytest.fail("取得了其他活进程的锁")
        assert read_json(path) == new
    assert not path.exists()


def test_resume_rejects_another_batch_log_before_client_creation(project, monkeypatch):
    root, workdir = project
    test = prepare_selection(project)
    # A foreign successful row cannot be mistaken for this batch's result.
    append_jsonl(workdir / "runs/test_final.jsonl", {"task_id": "test:T01:normal:N0:1", "run_id": "foreign", "error": None})
    def forbidden(*args, **kwargs):
        pytest.fail("拒绝异批次日志之前创建了模型客户端")
    from sandbox.cli import main
    args = ["run", "--dry-run", "--workspace", str(workdir), "--materials-dir", str(test), "--split", "test", "--final"]
    assert main(args, root=root, client_factory=forbidden) != 0


def test_final_material_change_rejected_before_scoring(project):
    root, workdir = project
    test = prepare_selection(project)
    assert invoke(project, "run", "--final", split="test", materials=test) == 0
    path = test / "T01.json"
    q = json.loads(path.read_text(encoding="utf-8"))
    q["answer_key"] += "被更改"
    path.write_text(json.dumps(q, ensure_ascii=False), encoding="utf-8")
    assert invoke(project, "sheet", split="test", materials=test) != 0
    assert not (workdir / "scoring/test_sheet.xlsx").exists()


def test_dryrun_does_not_read_formal_test_or_write_elsewhere(project, monkeypatch):
    root, workdir = project
    from sandbox.cli import main
    def forbidden(*args, **kwargs):
        pytest.fail("读取了被禁止的正式测试集正文")
    monkeypatch.setattr("sandbox.materials.load_questions", forbidden)
    args = ["validate", "--dry-run", "--materials-dir", str(root / "materials/test")]
    assert main(args, root=root) != 0
    assert main(["validate", "--dry-run", "--workspace", str(root / "outside")], root=root) != 0
    assert not (root / "outside").exists()


def test_unfinalized_scores_cannot_create_selection(project):
    root, workdir = project
    # Normal completed dev preparation already proves positive selection; remove
    # only its proof and frozen selection to simulate a copied partial scores CSV.
    prepare_selection(project)
    (workdir / "selection.json").unlink()
    (workdir / "scoring/dev_final_state.json").unlink()
    assert invoke(project, "select", materials=root / "tests/fixtures/dev") != 0


def test_prompt_values_are_not_interpreted_as_template_placeholders():
    question = {"question": "问题里原样含有 {pages}。"}
    text = E.render_answer(question, [], "问题：{question}\n网页：{pages}")
    assert "问题里原样含有 {pages}。" in text
    assert text.endswith("网页：没有检索到可用的网页。")

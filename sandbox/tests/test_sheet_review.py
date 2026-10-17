"""Regression checks for complete development sheets and quiet tokenization."""
import importlib
import json
import logging

import jieba
import pytest

from sandbox.common import SandboxError, successful_answers
from sandbox.llm import FakeClient
from sandbox.scoring import make_sheet
from test_acceptance import invoke, project
from test_scoring import config, populate, questions


def test_sheet_waits_for_all_development_answers_then_retry_succeeds(project, monkeypatch, capsys):
    root, workdir = project
    original = FakeClient.complete
    failures = []

    def fail_one_answer(self, prompt, params, classification=False):
        if not classification and not failures:
            failures.append(True)
            return {"text": "", "usage": {}, "latency_ms": 0,
                    "attempts": 1, "error": "模拟的一次回答接口失败"}
        return original(self, prompt, params, classification)

    monkeypatch.setattr(FakeClient, "complete", fail_one_answer)
    assert invoke(project, "run") == 2
    assert len(successful_answers(workdir, "dev")) == 27
    assert invoke(project, "sheet") == 2
    assert "重跑 run" in capsys.readouterr().err
    assert not (workdir / "scoring").exists()

    monkeypatch.setattr(FakeClient, "complete", original)
    assert invoke(project, "run") == 0
    assert len(successful_answers(workdir, "dev")) == 28
    assert invoke(project, "sheet") == 0
    assert (workdir / "scoring/dev_sheet.xlsx").exists()
    assert (workdir / "scoring/dev_state.json").exists()


@pytest.mark.parametrize("replacement", [99, 2])
def test_sheet_checks_expected_tasks_not_only_success_count(tmp_path, replacement):
    rows = populate(tmp_path)
    rows[0]["repeat"] = replacement
    (tmp_path / "runs/dev_answers.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8")
    with pytest.raises(SandboxError, match="重跑 run"):
        make_sheet(tmp_path, "dev", questions(), config())
    assert not (tmp_path / "scoring").exists()


def test_tokenization_suppresses_jieba_startup_messages(monkeypatch, caplog, capsys):
    from sandbox import retrieval

    with caplog.at_level(logging.DEBUG, logger="jieba"):
        importlib.reload(retrieval)
        monkeypatch.setattr(jieba.dt, "initialized", False)
        assert retrieval.tokenize("虚构的星舟城资料")
        assert jieba.default_logger.getEffectiveLevel() == logging.WARNING
    output = capsys.readouterr()
    assert "Building prefix dict" not in output.out + output.err
    assert not [record for record in caplog.records
                if record.name == "jieba" and record.levelno < logging.WARNING]

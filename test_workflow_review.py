"""v1.1 评审回归；全部输入均来自临时副本中的虚构示例和 fixtures。"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from sandbox import llm, selection
from sandbox.cli import main
from sandbox.common import SandboxError, load_config, read_json, sha256_file
from test_acceptance import project, invoke, prepare_selection, fill_fixture_scores, assert_hand_metrics


def snapshot(directory):
    return {p.relative_to(directory).as_posix(): sha256_file(p) for p in directory.rglob("*") if p.is_file()}


@pytest.mark.parametrize("command", ["classify", "run"])
def test_selected_dev_model_commands_reject_without_mutation_and_final_still_runs(project, command):
    root, workdir = project
    test = prepare_selection(project)
    before = snapshot(workdir)

    def forbidden():
        pytest.fail("选参后开发集命令不应创建客户端")

    args = [command, "--dry-run", "--workspace", str(workdir), "--materials-dir", str(root / "tests/fixtures/dev")]
    assert main(args, root=root, client_factory=forbidden) == 2
    assert snapshot(workdir) == before
    assert invoke(project, "run", "--final", split="test", materials=test) == 0


def test_selection_mismatch_names_changed_added_and_deleted_files(project):
    root, workdir = project
    prepare_selection(project)
    config = load_config(root / "configs.yaml")
    changed = [root / "prompts/answer.txt", root / "sandbox/__init__.py", root / "tests/fixtures/dev/D01.json"]
    for path in changed:
        path.write_bytes(path.read_bytes() + b"\n")
    removed = workdir / "scoring/dev_final.csv"
    removed.unlink()
    added = workdir / "runs/dev_unexpected.jsonl"
    added.write_text("{}\n", encoding="utf-8")
    with pytest.raises(SandboxError) as caught:
        selection.verify_selection(root, workdir, config, dry_run=True)
    for path in [*changed, removed, added]:
        assert path.relative_to(root).as_posix() in str(caught.value)


@pytest.mark.parametrize("fail", [False, True])
def test_smoke_uses_two_single_sdk_calls_without_formal_outputs_or_freeze(project, monkeypatch, capsys, fail):
    root, _ = project
    config = load_config(root / "configs.yaml")

    class Completions:
        calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            if fail:
                raise RuntimeError("provider secret must not be logged")
            text = (json.dumps({"content_type": "政府或监管发布", "content_grade": "A"}, ensure_ascii=False)
                    if "response_format" in kwargs else "虚构示例的固定回答。［1］")
            return SimpleNamespace(usage=SimpleNamespace(model_dump=lambda: {"prompt_tokens": 100, "completion_tokens": 20}),
                                   choices=[SimpleNamespace(message=SimpleNamespace(content=text))])

    sdk = Completions()
    client = llm.RealClient(config)
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=sdk))
    monkeypatch.setattr("sandbox.llm.time.sleep", lambda _: pytest.fail("smoke 不应重试"))
    before = snapshot(root)
    assert main(["smoke"], root=root, client_factory=lambda: client) == (2 if fail else 0)
    assert len(sdk.calls) == 2
    assert "response_format" not in sdk.calls[0] and sdk.calls[1]["response_format"] == {"type": "json_object"}
    assert sdk.calls[0]["model"] == sdk.calls[1]["model"] == config["model"]["name"]
    after = snapshot(root)
    assert all(name.startswith("dryrun/smoke/") for name in after.keys() - before.keys())
    assert all(after[name] == checksum for name, checksum in before.items())
    assert not any(name.endswith("dev_inputs.json") or "cache/" in name for name in after)
    output = json.loads(capsys.readouterr().out)
    assert output["success"] is not fail
    for result in output["requests"].values():
        assert result["model"] == config["model"]["name"] and result["attempts"] == 1
        assert "cost_cny" in result and "usage" in result
        if not fail:
            assert result["usage"]["prompt_tokens"] == 100 and result["cost_cny"] > 0
    assert "provider secret" not in json.dumps(output)


def test_smoke_dry_run_is_offline_and_does_not_freeze(project):
    root, _ = project
    assert main(["smoke", "--dry-run"], root=root) == 0
    assert len(list((root / "dryrun/smoke").glob("*.json"))) == 1
    assert not (root / "runs").exists() and not (root / "cache").exists()
    assert not (root / "dryrun/runs").exists()


def relocate(project):
    root, workdir = project
    destination = root.with_name(root.name + "_moved")
    shutil.copytree(root, destination, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    # 不可依赖仍可访问的旧副本；仅移动 pytest 创建的临时目录。
    old_copy = root.with_name(root.name + "_unavailable")
    assert root.resolve().parent == destination.resolve().parent == old_copy.resolve().parent
    root.rename(old_copy)
    return destination, destination / workdir.relative_to(root)


def test_relocation_after_selection_allows_final_batch(project):
    prepare_selection(project)
    moved = relocate(project)
    root, workdir = moved
    assert read_json(workdir / "selection.json")["inputs"]["dev_materials_dir"] == "tests/fixtures/dev"
    assert read_json(workdir / "session.json") == {"dev": "tests/fixtures/dev", "test": "tests/fixtures/test"}
    # 不显式指定材料目录，连会话里的相对路径一并验证。
    assert invoke(moved, "run", "--final", split="test") == 0
    for path in (workdir / "runs/test_final_batch.json", workdir / "runs/test_final.done"):
        assert "test_directory" not in read_json(path)["signature"]
    assert (root / "tests/fixtures/test/T01.json").is_file()


def test_relocation_after_final_allows_sheet_and_metrics(project):
    prepare_selection(project)
    assert invoke(project, "run", "--final", split="test") == 0
    assert invoke(project, "sheet", split="test") == 0
    fill_fixture_scores(project, "test")
    assert invoke(project, "import-scores", split="test") == 0
    assert invoke(project, "metrics", split="test") == 0
    moved = relocate(project)
    assert invoke(moved, "sheet", split="test") == 0
    assert invoke(moved, "metrics", split="test") == 0
    assert_hand_metrics(moved, "test")


@pytest.mark.parametrize("chosen", [{"W": "W2", "P": "P1"}, {"W": None, "P": None}])
def test_test_plan_uses_frozen_choice_without_test_materials_or_model(project, monkeypatch, capsys, chosen):
    root, workdir = project
    prepare_selection(project)
    capsys.readouterr()
    # 连假测试集和清单都移走，规划仍只能依赖开发集选参及预定规模。
    fake_test = root / "tests/fixtures/test"
    fake_test.rename(fake_test.with_name("sealed_elsewhere"))
    (workdir / "materials/test_manifest.json").unlink()
    if not any(chosen.values()):
        original = selection.verify_selection
        monkeypatch.setattr(selection, "verify_selection", lambda *args: {**original(*args), "selected": chosen})

    def forbidden(*args, **kwargs):
        pytest.fail("test plan 不得读取题目正文、核对测试正文哈希或创建模型")

    monkeypatch.setattr("sandbox.materials.load_questions", forbidden)
    monkeypatch.setattr("sandbox.materials.verify_manifest", forbidden)
    before = snapshot(workdir)
    assert main(["plan", "--split", "test", "--dry-run", "--workspace", str(workdir)], root=root, client_factory=forbidden) == 0
    assert snapshot(workdir) == before
    result = json.loads(capsys.readouterr().out)
    assert result["question_count"] == 10 and result["repeats"] == 2
    assert result["configurations"] == (["N0", "W2", "P1"] if any(chosen.values()) else ["N0"])
    assert result["answer_requests"] == (120 if any(chosen.values()) else 40)
    assert result["classification_requests_upper_bound"] == 40
    # 高峰价：回答 (3000×2+400×8)/1e6，判定 (2000×2+120×8)/1e6。
    assert result["estimated_cny"] == pytest.approx(result["answer_requests"] * .0092 + 40 * .00496)


def test_test_plan_requires_selection_without_reading_test(project, monkeypatch):
    root, _ = project
    monkeypatch.setattr("sandbox.materials.load_questions", lambda *a, **k: pytest.fail("读取了测试正文"))
    assert invoke(project, "plan", split="test") == 2


def test_seal_prints_sites_hash_for_new_and_unchanged_seal(project, capsys):
    root, _ = project
    for unchanged in (False, True):
        assert invoke(project, "seal", split="test", materials=root / "tests/fixtures/test") == 0
        result = json.loads(capsys.readouterr().out)
        assert result["sites_sha256"] == sha256_file(root / "materials/sites.csv")
        assert bool(result.get("unchanged")) is unchanged

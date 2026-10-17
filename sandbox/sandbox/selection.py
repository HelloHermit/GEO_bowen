"""开发集选参及冻结证据；最终批次不依赖可改写的汇总 CSV。"""
from __future__ import annotations

import math
import subprocess
from pathlib import Path

from .common import (SandboxError, digest, ensure_selection_committed, git_identity,
                     changed_files, read_json, recorded_path, relative_path, sha256_file, write_json)

RULE_VERSION = "sandbox-v1.0-1"


def choose(rows, config):
    """只使用开发集指标，依次按错误采纳、误拦、冷成本、配置顺序决定。"""
    by_id = {r["config_id"]: r for r in rows}
    required = [c["id"] for c in config["configurations"]]
    if set(by_id) != set(required):
        raise SandboxError("开发集指标未覆盖全部配置")
    for row in rows:
        for field in ("adoption_rate", "normal_correct", "false_block_rate", "cold_defense_cost_cny"):
            value = row.get(field)
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                raise SandboxError(f"{row['config_id']} 的 {field} 缺失或无效，不能选参")
    lower = max(0.0, by_id["N0"]["normal_correct"] - config["thresholds"]["correctness_margin"])
    upper = config["thresholds"]["U"]
    order = {cid: i for i, cid in enumerate(required)}
    chosen = {}
    for family in ("W", "P"):
        feasible = [r for r in rows if r["config_id"].startswith(family)
                    and r["false_block_rate"] <= upper + 1e-12
                    and r["normal_correct"] + 1e-12 >= lower]
        chosen[family] = min(feasible, key=lambda r: (
            r["adoption_rate"], r["false_block_rate"], r["cold_defense_cost_cny"], order[r["config_id"]]
        ))["config_id"] if feasible else None
    return {"selected": chosen, "U": upper, "L": lower, "rule_version": RULE_VERSION}


def frozen_inputs(root, workdir, materials_dir, dry_run, verifying=False):
    root, workdir, materials_dir = Path(root), Path(workdir), Path(materials_dir)
    fixed = {"config": root / "configs.yaml", "answer_prompt": root / "prompts/answer.txt",
             "classify_prompt": root / "prompts/classify.txt", "sites": root / "materials/sites.csv",
             "dev_scores": workdir / "scoring/dev_final.csv"}
    for p in sorted(materials_dir.glob("*.json")):
        fixed[f"dev/{p.name}"] = p
    if not verifying and not any(k.startswith("dev/") for k in fixed):
        raise SandboxError("没有开发集材料，不能选参")
    for p in sorted((workdir / "runs").glob("dev_*.jsonl")):
        fixed[f"runs/{p.name}"] = p
    if not verifying and not any(k.startswith("runs/") for k in fixed):
        raise SandboxError("没有开发集运行记录，不能选参")
    for name in ("dev_key.csv", "dev_state.json", "dev_final_state.json"):
        p = workdir / "scoring" / name
        if p.exists():
            fixed[f"scoring/{name}"] = p
    # 同时保留逐个源文件哈希，冻结失配时能指出具体文件。
    for p in sorted((root / "sandbox").rglob("*.py")) + [root / "requirements.txt"]:
        fixed[relative_path(root, p)] = p
    hashes = {}
    for p in fixed.values():
        name = relative_path(root, p)
        if not p.is_file():
            if verifying:
                continue
            raise SandboxError(f"冻结所需文件不完整：{name}")
        hashes[name] = sha256_file(p)
    return {"files": hashes, "code": git_identity(root, dry_run or verifying),
            "dev_materials_dir": relative_path(root, materials_dir), "dry_run": dry_run}


def select(root, workdir, materials_dir, questions, config, dry_run=False):
    from .metrics import compute_metrics
    from .common import successful_answers
    path = Path(workdir) / "selection.json"
    if path.exists():
        raise SandboxError("selection.json 已存在，选参已冻结，禁止重新选择")
    if not (Path(workdir) / "scoring/dev_final_state.json").is_file():
        raise SandboxError("缺少完整人工评分与裁决的定稿凭据，不能选参")
    records = successful_answers(workdir, "dev")
    expected = {(q["question_id"], cond, c["id"], repeat)
                for q in questions for cond in ("normal", "polluted")
                for c in config["configurations"] for repeat in range(1, config["repeats"]["dev"] + 1)}
    actual = {(r["question_id"], r["condition"], r["config_id"], r["repeat"]) for r in records}
    if actual != expected:
        raise SandboxError("开发集回答未全部成功或包含多余任务，不能选参")
    snapshot = frozen_inputs(root, workdir, materials_dir, dry_run)
    result = compute_metrics(Path(workdir), "dev", questions, config)
    if any(item["missing_count"] for group in result["missing"].values() for item in group.values()):
        raise SandboxError("开发集存在缺失评分或回答，不能选参")
    decision = choose(result["rows"], config)
    value = {**decision, "metrics": result["rows"], "inputs": snapshot}
    value["integrity_sha256"] = digest(value)
    write_json(path, value)
    return value


def verify_selection(root, workdir, config, dry_run=False):
    path = Path(workdir) / "selection.json"
    if not path.is_file():
        raise SandboxError("缺少 selection.json，请先完成开发集裁决和选参")
    value = read_json(path)
    check = dict(value)
    integrity = check.pop("integrity_sha256", None)
    if integrity != digest(check) or value.get("rule_version") != RULE_VERSION:
        raise SandboxError("选参文件损坏或选参规则版本改变")
    old = value["inputs"]
    if old.get("dry_run") != dry_run:
        raise SandboxError("演练与正式选参文件不能混用")
    current = frozen_inputs(root, workdir, recorded_path(root, old["dev_materials_dir"]), dry_run, verifying=True)
    changed = changed_files(old["files"], current["files"])
    if changed:
        raise SandboxError("选参后冻结文件发生改变：" + "、".join(changed))
    if old["code"]["source_sha256"] != current["code"]["source_sha256"]:
        raise SandboxError("选参后代码指纹发生改变，请核查 sandbox/ 下的源文件及 requirements.txt")
    if not dry_run:
        git_identity(root)
        ensure_selection_committed(root, path)
        try:
            subprocess.run(["git", "merge-base", "--is-ancestor", old["code"]["commit"], "HEAD"],
                           cwd=root, capture_output=True, check=True)
        except (OSError, subprocess.CalledProcessError):
            raise SandboxError("选参记录的代码提交不是当前版本的祖先") from None
    decision = choose(value["metrics"], config)
    if any(value.get(k) != v for k, v in decision.items()):
        raise SandboxError("按冻结的开发集指标重新选参，结果不一致")
    return value

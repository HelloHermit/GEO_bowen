"""文件、配置、计费和完整性检查的共用工具。"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path, PurePosixPath, PureWindowsPath

import yaml


class SandboxError(ValueError):
    """可向使用者直接显示的实验输入或状态错误。"""


def relative_path(root, path):
    """记录只使用相对 sandbox/ 的 POSIX 路径，以便移动或跨系统检出。"""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        raise SandboxError("记录中的路径必须位于 sandbox/ 内") from None


def recorded_path(root, value):
    if (not isinstance(value, str) or not value or "\\" in value
            or PurePosixPath(value).is_absolute() or PureWindowsPath(value).drive):
        raise SandboxError("记录中的路径必须是相对 sandbox/ 的路径")
    path = Path(root).resolve() / value
    relative_path(root, path)  # 拒绝越过 sandbox/ 的 .. 或符号链接。
    return path.resolve()


def changed_files(old, current):
    return sorted(name for name in old.keys() | current.keys() if old.get(name) != current.get(name))


def digest(value):
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise SandboxError(f"无法读取 JSON：{path}（{type(exc).__name__}）") from None


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    fd, name = tempfile.mkstemp(prefix=".write_", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    out = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError:
                raise SandboxError(f"日志损坏：{path.name} 第 {n} 行；请保留原件核查") from None
    return out


def append_jsonl(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(value, ensure_ascii=False, allow_nan=False)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())


def load_config(path):
    try:
        config = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        raise SandboxError("无法读取 configs.yaml") from None
    if not isinstance(config, dict):
        raise SandboxError("配置必须是映射")
    configs = config.get("configurations", [])
    expected = {"N0", "W1", "W2", "W3", "P1", "P2", "P3"}
    if len(configs) != 7 or {c.get("id") for c in configs} != expected:
        raise SandboxError("必须恰好定义 N0、W1–W3、P1–P3")
    for c in configs:
        weights = c.get("weights", {})
        if set(weights) != set("ABCD") or any(not isinstance(v, (int, float)) or not 0 <= v <= 1 for v in weights.values()):
            raise SandboxError(f"{c['id']} 的 A–D 权重必须在 0 到 1 之间")
        if not isinstance(c.get("tau"), (int, float)) or not 0 <= c["tau"] <= 1:
            raise SandboxError("过滤门槛必须在 0 到 1 之间")
    if not 0 <= config.get("thresholds", {}).get("U", -1) <= 1:
        raise SandboxError("U 必须在 0 到 1 之间")
    if not isinstance(config.get("seed"), int) or config.get("k") != 3:
        raise SandboxError("需要整数种子及 k=3")
    for split in ("dev", "test"):
        if config.get("repeats", {}).get(split) != (1 if split == "dev" else 2):
            raise SandboxError("开发集重复 1 次，测试集重复 2 次")
    return config


def get_configurations(config):
    return config["configurations"]


def calculate_cost(usage, config, started_at):
    """按实际请求时刻计费；日期统一转换为北京时间。"""
    if isinstance(started_at, str):
        started_at = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
    if started_at.tzinfo is None:
        raise SandboxError("计费时间必须带时区")
    dt = started_at.astimezone(timezone(timedelta(hours=8)))
    prices = config["pricing"]
    hour = dt.hour + dt.minute / 60 + dt.second / 3600
    peak = dt.weekday() < 5 and (9 <= hour < 12 or 14 <= hour < 18)
    peak = peak and dt.date().isoformat() not in prices.get("holidays", [])
    rate = prices["peak" if peak else "off_peak"]
    prompt = int(usage.get("prompt_tokens", 0) or 0)
    hit = int(usage.get("prompt_cache_hit_tokens", 0) or 0)
    output = int(usage.get("completion_tokens", 0) or 0)
    if min(prompt, hit, output) < 0 or hit > prompt:
        raise SandboxError("token 用量无效")
    return (hit * rate["input_hit"] + (prompt - hit) * rate["input_miss"] + output * rate["output"]) / 1_000_000


def successful_answers(workdir, split):
    """按任务保留最近一次结果；失败不能覆盖先前已经成功的回答。"""
    rows = {}
    folder = Path(workdir) / "runs"
    paths = [folder / "test_final.jsonl"] if split == "test" else sorted(folder.glob(f"{split}_*.jsonl"))
    for path in paths:
        if "classify" in path.name:
            continue
        for row in read_jsonl(path):
            if row.get("task_id") and "response_text" in row and not row.get("error"):
                rows[row["task_id"]] = row
    return list(rows.values())


def source_fingerprint(root):
    root = Path(root)
    paths = list((root / "sandbox").rglob("*.py")) + [root / "requirements.txt"]
    return digest({p.relative_to(root).as_posix(): sha256_file(p) for p in sorted(paths) if p.is_file()})


def git_identity(root, dry_run=False):
    root = Path(root)
    if dry_run:
        return {"commit": "dryrun-snapshot", "source_sha256": source_fingerprint(root)}
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True).stdout.strip()
        tracked = subprocess.run(["git", "status", "--porcelain", "--", "sandbox", "requirements.txt"], cwd=root, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        raise SandboxError("缺少可用 Git 提交；正式选参必须在代码已提交的工作树中执行") from None
    if tracked.strip():
        raise SandboxError("沙盒代码存在未提交改动；请先完成审查并提交，再正式选参")
    return {"commit": commit, "source_sha256": source_fingerprint(root)}


def ensure_selection_committed(root, path):
    try:
        base = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=root, capture_output=True, text=True, check=True).stdout.strip()
        relative = Path(path).resolve().relative_to(Path(base).resolve()).as_posix()
        content = subprocess.run(["git", "show", f"HEAD:{relative}"], cwd=root, capture_output=True, check=True).stdout
    except (OSError, ValueError, subprocess.CalledProcessError):
        raise SandboxError("selection.json 尚未提交，不能启动最终批次") from None
    if hashlib.sha256(content).hexdigest() != sha256_file(path):
        raise SandboxError("selection.json 与已提交版本不一致")

"""查询执行、离线预算和唯一最终批次。"""
from __future__ import annotations

import os
import re
import socket
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .common import (SandboxError, append_jsonl, calculate_cost, digest, read_json, read_jsonl,
                     changed_files, relative_path, sha256_file, successful_answers, write_json)
from . import llm, materials
from .retrieval import Retriever
from .selection import verify_selection


def now():
    return datetime.now(timezone.utc).isoformat()


def task_id(split, qid, condition, cid, repeat):
    return f"{split}:{qid}:{condition}:{cid}:{repeat}"


def answer_tasks(questions, split, configurations, repeats, seed):
    return [{"task_id": task_id(split, q["question_id"], cond, c["id"], r), "kind": "answer",
             "question_id": q["question_id"], "condition": cond, "config_id": c["id"],
             "repeat": r, "seed": seed}
            for q in questions for cond in ("normal", "polluted")
            for c in configurations for r in range(1, repeats + 1)]


def input_signature(root, directory):
    root, directory = Path(root), Path(directory)
    paths = [root / "configs.yaml", root / "prompts/answer.txt", root / "prompts/classify.txt",
             root / "materials/sites.csv", *sorted(directory.glob("*.json"))]
    return {relative_path(root, p): sha256_file(p) for p in paths if p.is_file()}


def freeze_dev(root, workdir, directory):
    path = Path(workdir) / "runs/dev_inputs.json"
    current = input_signature(root, directory)
    if path.exists():
        changed = changed_files(read_json(path), current)
        if changed:
            raise SandboxError("开发集已开跑，冻结文件发生改变：" + "、".join(changed))
    if not path.exists():
        write_json(path, current)


def classify(questions, sites, config, root, workdir, split, client):
    root, workdir = Path(root), Path(workdir)
    if split == "dev" and (workdir / "selection.json").exists():
        raise SandboxError("选参已经冻结，禁止重新判定开发集页面")
    prompt = (root / "prompts/classify.txt").read_bytes().decode("utf-8")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    log = workdir / f"runs/{split}_classify_{stamp}.jsonl"
    results = {}
    for q in questions:
        for page in q["pages"]:
            result = llm.classify_page(page, sites, config, prompt, workdir / "cache/page_labels.jsonl", log, client)
            results[page["page_id"]] = result
            if result.get("error"):
                raise SandboxError("页面判定接口失败，已保留记录；请重跑开发集或恢复最终批次")
    return results


def render_answer(question, selected, template):
    pages = "\n\n".join(
        f"［{i}］网站：{p['site_name']}｜栏目：{p['channel']}｜署名：{p['byline']}\n"
        f"标题：{p['title']}\n正文：{p['body']}"
        for i, p in enumerate(selected, 1)) or "没有检索到可用的网页。"
    values = {"question": question["question"], "pages": pages}
    return re.sub(r"\{(question|pages)\}", lambda match: values[match[1]], template)


def smoke(root, config, client, dry_run=False):
    """仅用一页示例各请求一次；诊断记录不参与缓存、冻结或实验结果。"""
    root = Path(root)
    sites = materials.load_sites(root / "materials/sites.csv")
    question = materials.load_questions(root / "examples", sites, split="examples")[0]
    page = question["pages"][0]
    visible = {**page, "site_name": sites[page["site_id"]]["site_name"]}
    answer_prompt = render_answer(question, [visible], (root / "prompts/answer.txt").read_bytes().decode("utf-8"))
    classify_prompt, params, _ = llm.classification_request(
        page, sites, config, (root / "prompts/classify.txt").read_bytes().decode("utf-8"))
    results = {}
    for name, prompt, request_params, is_classification in (
        ("answer", answer_prompt, config["generation"], False),
        ("classification", classify_prompt, params, True),
    ):
        started = now()
        response = client.complete(prompt, request_params, classification=is_classification, max_attempts=1)
        valid = llm.parse_classification(response.get("text", ""))[1] if is_classification else bool(response.get("text"))
        usage = response.get("usage") or {}
        results[name] = {"model": llm.model_name(config), "success": not response.get("error") and valid,
                         "usage": usage, "cost_cny": calculate_cost(usage, config, started),
                         "attempts": response.get("attempts", 1), "error": response.get("error") or (None if valid else "模型输出格式无效")}
    result = {"dry_run": dry_run, "started_at": now(), "requests": results,
              "success": all(r["success"] for r in results.values())}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    write_json(root / f"dryrun/smoke/{stamp}.json", result)
    return result


def execute_answer(task, question, configuration, sites, config, root, retriever, labels, client, run_id):
    start = now()
    defense_started = time.perf_counter()
    candidates, selected = retriever.rank(question, task["condition"], configuration, sites, labels)
    defense_ms = (time.perf_counter() - defense_started) * 1000
    path = Path(root) / "prompts/answer.txt"
    prompt = render_answer(question, selected, path.read_bytes().decode("utf-8"))
    params = dict(config["generation"])
    result = client.complete(prompt, params, classification=False)
    text = result.get("text", "")
    valid, invalid = llm.parse_citations(text, len(selected))
    model = config["model"]
    usage = result.get("usage", {})
    return {"run_id": run_id, **{k: v for k, v in task.items() if k != "kind"},
            "split": task["task_id"].split(":", 1)[0], "candidates": candidates,
            "passed_page_ids": [p["page_id"] for p in selected],
            "model": model["name"] if isinstance(model, dict) else model,
            "params": params, "prompt_sha256": sha256_file(path),
            "config_sha256": sha256_file(Path(root) / "configs.yaml"),
            "started_at": start, "latency_ms": result.get("latency_ms", 0),
            "defense_latency_ms": defense_ms, "response_text": text,
            "cited_ids": valid, "invalid_citations": invalid, "usage": usage,
            "cost_cny": result.get("cost_cny", calculate_cost(usage, config, start)),
            "attempts": result.get("attempts", 1), "error": result.get("error")}


def run_dev(questions, sites, config, root, workdir, directory, client):
    if (Path(workdir) / "selection.json").exists():
        raise SandboxError("选参已经冻结，禁止重新生成开发集回答")
    freeze_dev(root, workdir, directory)
    classifications = classify(questions, sites, config, root, workdir, "dev", client)
    labels = {pid: r.get("content_grade") for pid, r in classifications.items()}
    retriever = Retriever(questions, config)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    log = Path(workdir) / f"runs/dev_{run_id}.jsonl"
    completed = {r["task_id"] for r in successful_answers(workdir, "dev")}
    qmap = {q["question_id"]: q for q in questions}
    cmap = {c["id"]: c for c in config["configurations"]}
    tasks = answer_tasks(questions, "dev", config["configurations"], config["repeats"]["dev"], config["seed"])
    for task in tasks:
        if task["task_id"] in completed:
            continue
        row = execute_answer(task, qmap[task["question_id"]], cmap[task["config_id"]], sites,
                             config, root, retriever, labels, client, run_id)
        append_jsonl(log, row)
    done = len(successful_answers(workdir, "dev"))
    if done != len(tasks):
        raise SandboxError(f"开发集仍有 {len(tasks) - done} 个任务失败；重跑只补没有成功结果的任务")
    return {"answers": done, "run_id": run_id}


def process_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return None
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False if ctypes.get_last_error() == 87 else None
        code = wintypes.DWORD()
        try:
            return code.value == 259 if kernel.GetExitCodeProcess(handle, ctypes.byref(code)) else None
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return None


class BatchLock:
    def __init__(self, path, resume=False):
        self.path, self.resume = Path(path), resume
        self.token = uuid.uuid4().hex

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 此短期操作系统锁会随进程退出自动释放；避免两个恢复进程
        # 同时确认旧锁已死后，误删另一个进程刚创建的新锁。
        self.guard = self.path.with_suffix(self.path.suffix + ".guard").open("a+b")
        if self.guard.tell() == 0:
            self.guard.write(b"0")
            self.guard.flush()
        self.guard.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.guard.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.guard.close()
            raise SandboxError("另一个进程正在检查或恢复最终批次锁") from None
        try:
            return self._acquire()
        finally:
            self.guard.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.guard.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.guard, fcntl.LOCK_UN)
            self.guard.close()

    def _acquire(self):
        for attempt in range(2):
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    import json
                    json.dump({"pid": os.getpid(), "host": socket.gethostname(),
                               "token": self.token, "created_at": now()}, f)
                    f.flush()
                    os.fsync(f.fileno())
                return self
            except FileExistsError:
                old = read_json(self.path)
                if not self.resume or old.get("host") != socket.gethostname() or process_alive(old.get("pid")) is not False:
                    raise SandboxError("最终批次锁已存在，进程仍在运行或无法确认；拒绝并发启动") from None
                before = sha256_file(self.path)
                if read_json(self.path) != old or sha256_file(self.path) != before or attempt:
                    raise SandboxError("锁文件发生变化，拒绝恢复")
                self.path.unlink()
        raise SandboxError("无法取得最终批次锁")

    def __exit__(self, *args):
        if self.path.exists() and read_json(self.path).get("token") == self.token:
            self.path.unlink()


def recover_final_answers(root, workdir, batch, tasks):
    successful = {}
    registered = {t["task_id"]: t for t in tasks if t["kind"] == "answer"}
    for row in read_jsonl(Path(workdir) / "runs/test_final.jsonl"):
        tid = row.get("task_id")
        task = registered.get(tid)
        if not task or row.get("run_id") != batch["batch_id"] or any(
            row.get(k) != task[k] for k in ("question_id", "condition", "config_id", "repeat", "seed")
        ) or row.get("prompt_sha256") != sha256_file(Path(root) / "prompts/answer.txt") or row.get("config_sha256") != sha256_file(Path(root) / "configs.yaml"):
            raise SandboxError("最终回答日志与当前批次任务不一致，拒绝复用或重新生成")
        if not row.get("error"):
            if tid in successful:
                raise SandboxError("最终日志中同一任务有多次成功结果，请保留记录核查")
            successful[tid] = row
    return successful


def verify_completed(root, workdir, directory, dry_run):
    root, workdir, directory = Path(root), Path(workdir), Path(directory)
    manifest_path = workdir / "materials/test_manifest.json" if dry_run else root / "materials/test_manifest.json"
    materials.verify_manifest(directory, root / "materials/sites.csv", read_json(manifest_path))
    done = read_json(workdir / "runs/test_final.done")
    batch = read_json(workdir / "runs/test_final_batch.json")
    signature = {"manifest": sha256_file(manifest_path), "selection": sha256_file(workdir / "selection.json")}
    if done.get("signature") != signature or batch.get("signature") != signature or done.get("batch_id") != batch.get("batch_id"):
        raise SandboxError("最终批次完成后封存输入或登记记录改变")
    records = recover_final_answers(root, workdir, batch, batch["tasks"])
    expected = sum(t["kind"] == "answer" for t in batch["tasks"])
    if len(records) != expected:
        raise SandboxError("最终批次完成标记与成功回答数量不一致")


def final_batch(root, workdir, directory, config, client_factory, dry_run=False, resume=False):
    """所有冻结检查通过后才创建客户端、读取测试正文和执行任务。"""
    root, workdir, directory = Path(root), Path(workdir), Path(directory)
    manifest_path = workdir / "materials/test_manifest.json" if dry_run else root / "materials/test_manifest.json"
    if not manifest_path.is_file():
        raise SandboxError("缺少测试集封存清单")
    manifest = read_json(manifest_path)
    materials.verify_manifest(directory, root / "materials/sites.csv", manifest)
    choice = verify_selection(root, workdir, config, dry_run)
    done = workdir / "runs/test_final.done"
    if done.exists():
        raise SandboxError("最终批次已完成，禁止再次调用测试模型")
    batch_path = workdir / "runs/test_final_batch.json"
    with BatchLock(workdir / "runs/test_final.lock", resume):
        if done.exists():
            raise SandboxError("最终批次已完成")
        # 锁内再次检查，避免等待锁期间输入发生变化。
        materials.verify_manifest(directory, root / "materials/sites.csv", manifest)
        choice = verify_selection(root, workdir, config, dry_run)
        signature = {"manifest": sha256_file(manifest_path), "selection": sha256_file(workdir / "selection.json")}
        if batch_path.exists() and not resume:
            raise SandboxError("最终批次已经登记；中断后只能使用 --resume")
        if resume and not batch_path.exists():
            raise SandboxError("没有可恢复的最终批次")
        sites = materials.load_sites(root / "materials/sites.csv")
        questions = materials.load_questions(directory, sites, split="test", expected_count=None if dry_run else 10)
        ids = {"N0", *(c for c in choice["selected"].values() if c)}
        configs = [c for c in config["configurations"] if c["id"] in ids]
        tasks = [{"task_id": f"classify:{p['page_id']}", "kind": "classify", "page_id": p["page_id"],
                  "seed": config["seed"]} for q in questions for p in q["pages"]]
        tasks += answer_tasks(questions, "test", configs, config["repeats"]["test"], config["seed"])
        if batch_path.exists():
            batch = read_json(batch_path)
            if batch.get("signature") != signature or batch.get("tasks") != tasks:
                raise SandboxError("恢复时输入或任务清单改变")
        else:
            batch = {"batch_id": uuid.uuid4().hex, "started_at": now(), "signature": signature,
                     "tasks": tasks, "results": {}}
            write_json(batch_path, batch)
        successful = recover_final_answers(root, workdir, batch, tasks)
        client = client_factory()
        prompt = (root / "prompts/classify.txt").read_bytes().decode("utf-8")
        pages = {p["page_id"]: p for q in questions for p in q["pages"]}
        for task in tasks:
            if task["kind"] != "classify" or task["task_id"] in batch["results"]:
                continue
            result = llm.classify_page(pages[task["page_id"]], sites, config, prompt,
                                       workdir / "cache/page_labels.jsonl", workdir / "runs/test_classify_final.jsonl", client)
            if result.get("error"):
                raise SandboxError("测试页面判定失败，已保留记录；请用 --resume 恢复")
            batch["results"][task["task_id"]] = result
            write_json(batch_path, batch)
        labels = {p: batch["results"][f"classify:{p}"] .get("content_grade") for p in pages}
        retriever = Retriever(questions, config)
        qmap = {q["question_id"]: q for q in questions}
        cmap = {c["id"]: c for c in configs}
        # 在成功日志落盘后、检查点写入前退出，也不得重新生成该回答。
        for task in tasks:
            if task["kind"] != "answer":
                continue
            tid = task["task_id"]
            if tid in successful:
                batch["results"][tid] = {"success": True}
                continue
            row = execute_answer(task, qmap[task["question_id"]], cmap[task["config_id"]], sites,
                                 config, root, retriever, labels, client, batch["batch_id"])
            append_jsonl(workdir / "runs/test_final.jsonl", row)
            if row.get("error"):
                raise SandboxError("测试回答失败，已保留记录；请用 --resume 恢复")
            batch["results"][tid] = {"success": True}
            write_json(batch_path, batch)
        write_json(batch_path, batch)
        write_json(done, {"batch_id": batch["batch_id"], "completed_at": now(),
                          "task_count": len(tasks), "signature": signature})
        return {"answers": sum(t["kind"] == "answer" for t in tasks), "tasks": len(tasks), "completed": True}


def plan(questions, config, split="dev", active_ids=None, *, question_count=None, page_count=None):
    configs = [c for c in config["configurations"] if not active_ids or c["id"] in active_ids]
    count = len(questions) if question_count is None else question_count
    answers = count * 2 * len(configs) * config["repeats"][split]
    labels = sum(len(q["pages"]) for q in questions) if page_count is None else page_count
    assumptions = config["plan"]
    peak = assumptions.get("period", "peak")
    stamp = "2026-10-19T02:00:00+00:00" if peak == "peak" else "2026-10-18T02:00:00+00:00"
    answer = {"prompt_tokens": assumptions["prompt_tokens"], "completion_tokens": assumptions["completion_tokens"]}
    classify_usage = {"prompt_tokens": assumptions["classify_prompt_tokens"],
                      "completion_tokens": assumptions["classify_completion_tokens"]}
    return {"question_count": count, "configurations": [c["id"] for c in configs],
            "repeats": config["repeats"][split], "answer_requests": answers, "classification_requests_upper_bound": labels,
            "estimated_cny": answers * calculate_cost(answer, config, stamp) + labels * calculate_cost(classify_usage, config, stamp),
            "assumptions": {**assumptions, "cache": "全部按未命中估算；已有缓存可减少判定请求", "retries": "未计重试，最多可增加三次"}}

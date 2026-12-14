"""所有演练产物均写入 dryrun/，不会借用正式测试集。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import experiment as E
from . import llm, materials, metrics, scoring, selection
from .common import SandboxError, load_config, read_json, recorded_path, relative_path, write_json


def inside(path, parent):
    return path == parent or parent in path.parents


def parser():
    ap = argparse.ArgumentParser(description="GEO 本地来源分级沙盒")
    sub = ap.add_subparsers(dest="command", required=True)
    smoke = sub.add_parser("smoke", help="用一页示例各检查一次回答和判定接口，仅写 dryrun/smoke/")
    smoke.add_argument("--dry-run", action="store_true", help="用假模型检查 smoke 流程，不联网")
    for command in ("validate", "seal", "classify", "plan", "run", "sheet", "import-scores", "metrics", "select"):
        p = sub.add_parser(command)
        p.add_argument("--split", choices=("dev", "test"), default="dev")
        p.add_argument("--dry-run", action="store_true", help="仅使用 examples/ 或 tests/fixtures/，结果写入 dryrun/")
        p.add_argument("--materials-dir", type=Path)
        p.add_argument("--workspace", type=Path, help="仅演练可用，必须位于 dryrun/ 下")
        if command == "run":
            p.add_argument("--final", action="store_true")
            p.add_argument("--resume", action="store_true")
        if command == "import-scores":
            p.add_argument("--primary", type=Path)
            p.add_argument("--secondary", type=Path)
            p.add_argument("--adjudication", type=Path)
    return ap


def paths(args, root):
    root = root.resolve()
    if args.workspace and not args.dry_run:
        raise SandboxError("正式运行不能指定其他输出目录")
    workdir = (args.workspace or root / "dryrun").resolve() if args.dry_run else root
    if args.dry_run and not inside(workdir, (root / "dryrun").resolve()):
        raise SandboxError("演练目录必须位于 sandbox/dryrun/ 内")
    if args.dry_run and any(inside(workdir, (root / p).resolve()) for p in ("materials", "examples", "tests")):
        raise SandboxError("演练输出目录不能覆盖输入材料")
    if args.command == "select" and args.split != "dev":
        raise SandboxError("只能用开发集选参")
    if args.command == "seal" and args.split != "test":
        raise SandboxError("seal 只用于测试集")
    if args.command == "seal" and not args.materials_dir:
        raise SandboxError("seal 必须显式指定 --materials-dir")
    remembered = workdir / "session.json"
    session = read_json(remembered) if remembered.exists() else {}
    directory = args.materials_dir
    if directory is None:
        directory = (recorded_path(root, session[args.split]) if args.split in session
                     else root / ("examples" if args.dry_run else f"materials/{args.split}"))
    directory = directory.resolve()
    if args.dry_run:
        allowed = [root / "examples", root / "tests/fixtures"]
        if not any(inside(directory, p.resolve()) for p in allowed):
            raise SandboxError("--dry-run 只允许 examples/ 和 tests/fixtures/ 内的假材料，不读取正式材料")
    elif args.command == "seal":
        if inside(directory, root.parent.resolve()):
            raise SandboxError("正式测试集必须在仓库外的单独文件夹封存")
    elif directory != (root / f"materials/{args.split}").resolve():
        raise SandboxError("正式命令只能读取本集合的指定材料目录")
    return root, workdir, directory, session


def main(argv=None, root=None, client_factory=None):
    args = parser().parse_args(argv)
    root = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    try:
        if args.command == "smoke":
            config = load_config(root / "configs.yaml")
            factory = client_factory or ((lambda: llm.FakeClient(config)) if args.dry_run else (lambda: llm.RealClient(config)))
            result = E.smoke(root, config, factory(), args.dry_run)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["success"] else 2
        root, workdir, directory, session = paths(args, root)
        config = load_config(root / "configs.yaml")
        if args.split == "dev" and args.command in ("classify", "run") and (workdir / "selection.json").exists():
            raise SandboxError("选参已经冻结，禁止重新判定页面或生成开发集回答")
        if args.command == "run":
            if args.split == "test" and not args.final:
                raise SandboxError("测试集只能用 run --split test --final 运行")
            if args.split == "dev" and (args.final or args.resume):
                raise SandboxError("--final 和 --resume 只用于测试集最终批次")
        if args.split == "test" and args.command not in ("seal", "plan", "run", "sheet", "import-scores", "metrics"):
            raise SandboxError("测试集不得在最终批次外校验正文或判定页面")
        if args.split == "test" and args.command in ("sheet", "import-scores", "metrics"):
            if not (workdir / "runs/test_final.done").exists():
                raise SandboxError("最终批次尚未完成，不能读取测试评分或统计")
            E.verify_completed(root, workdir, directory, args.dry_run)
        if args.split == "dev" and args.command in ("sheet", "import-scores", "metrics", "select"):
            if (workdir / "runs/dev_inputs.json").exists():
                E.freeze_dev(root, workdir, directory)
        factory = client_factory or ((lambda: llm.FakeClient(config)) if args.dry_run else (lambda: llm.RealClient(config)))
        if args.command == "run" and args.split == "test":
            result = E.final_batch(root, workdir, directory, config, factory, args.dry_run, args.resume)
        elif args.command == "plan" and args.split == "test":
            choice = selection.verify_selection(root, workdir, config, args.dry_run)
            ids = {"N0", *(c for c in choice["selected"].values() if c)}
            result = E.plan(None, config, "test", ids, question_count=10, page_count=40)
            result["assumptions"]["materials"] = "不读取测试正文；按预定设计 10 题、每题 4 页、2 次重复估算（演练也采用此规模）"
        elif args.command == "seal":
            # seal 可读取外置正文，但输出不包含正文、答案、标题或分类结果。
            sites = materials.load_sites(root / "materials/sites.csv")
            materials.load_questions(directory, sites, split="test", expected_count=None if args.dry_run else 10)
            manifest = materials.seal_manifest(directory, root / "materials/sites.csv")
            target = workdir / "materials/test_manifest.json" if args.dry_run else root / "materials/test_manifest.json"
            if target.exists():
                materials.verify_manifest(directory, root / "materials/sites.csv", read_json(target))
                result = {"sealed": True, "unchanged": True}
            else:
                write_json(target, manifest)
                result = {"sealed": True, "files": len(manifest["files"]), "combined_sha256": manifest["combined_sha256"]}
            result["sites_sha256"] = manifest["sites_sha256"]
        else:
            sites = materials.load_sites(root / "materials/sites.csv")
            expected = None if args.dry_run else 10
            questions = materials.load_questions(directory, sites, split=None if args.dry_run else args.split, expected_count=expected)
            if args.command in ("classify", "run") and args.split == "dev":
                E.freeze_dev(root, workdir, directory)
            if args.command == "validate":
                result = {"valid": True, "questions": len(questions), "pages": sum(len(q["pages"]) for q in questions)}
            elif args.command == "classify":
                result = E.classify(questions, sites, config, root, workdir, args.split, factory())
                result = {"pages": len(result), "ungraded": sum(not r.get("valid") for r in result.values())}
            elif args.command == "plan":
                result = E.plan(questions, config, args.split)
            elif args.command == "run":
                result = E.run_dev(questions, sites, config, root, workdir, directory, factory())
            elif args.command == "sheet":
                result = scoring.make_sheet(workdir, args.split, questions, config)
            elif args.command == "import-scores":
                result = scoring.import_scores(workdir, args.split, config, args.primary, args.secondary, args.adjudication)
            elif args.command == "metrics":
                result = metrics.write_metrics(workdir, args.split, questions, config)
            elif args.command == "select":
                result = selection.select(root, workdir, directory, questions, config, args.dry_run)
            else:
                raise SandboxError("未知命令")
        # 演练只记假材料的位置；正式命令使用固定材料路径，不需要会话文件。
        if args.dry_run and args.command in ("validate", "classify", "run", "seal"):
            session[args.split] = relative_path(root, directory)
            write_json(workdir / "session.json", session)
        if isinstance(result, dict) and "rows" in result:
            result = {"written": True, "configurations": len(result["rows"])}
        elif args.command == "select":
            result = {"selected": result["selected"], "U": result["U"], "L": result["L"]}
        print(json.dumps(result, ensure_ascii=False, default=str))
        return 0
    except (SandboxError, FileNotFoundError) as exc:
        print(f"拒绝运行：{exc}", file=sys.stderr)
        return 2



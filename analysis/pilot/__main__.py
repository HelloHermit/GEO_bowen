"""命令行入口。在仓库根目录运行：python -m analysis.pilot <步骤>

步骤按顺序是 merge、supplement、prepare、kappa、finalize、report；demo 用模拟数据把六步跑一遍。
inbox 把项目负责人拖进 data/pilot/inbox/ 的文件放到位，每次跑其他步骤之前先跑它。
"""
import argparse
import tempfile
from pathlib import Path

from . import config as C
from . import pipeline as P

NEXT = {
    "merge": "看合并检查.md，改好记录表后重跑 merge；没有问题了就运行 supplement（标注前也可以先跑 report 看前三部分）",
    "supplement": "把补定表分别发给建模、写作与文献；补完交回后运行 prepare",
    "prepare": "把两份标注工作簿分别发给两位标注员（不要附 pages.csv 和标注分配.md）；都标完后运行 kappa",
    "kappa": "项目负责人填裁决.xlsx；填完后运行 finalize",
    "finalize": "看定稿检查.md；判定人填采纳判定.xlsx，填完后运行 report",
    "report": "报告写好了",
}


def _show(step, res, out_dir, hint=True):
    out = Path(out_dir)
    if step == "merge":
        print(f"回答 {res['answers']} 个，引用 {res['citations']} 条。")
        if res["issues"]:
            print(f"发现 {len(res['issues'])} 类需要处理的问题：" + "；".join(res["issues"]))
        print(f"详见 {out / '合并检查.md'}")
    elif step == "supplement":
        if res["new"]:
            print(f"新列第 {res['batch']} 批补定表 {res['new']} 行：" + "，".join(f"{r} {n} 行" for r, n in res["by_role"].items()))
        else:
            print("没有新的要补定的网站。")
        if res["pending_before"] or res["problems"]:
            print(f"以前各批还有 {res['pending_before']} 行没补完或填得不对。")
        print(f"详见 {out / '补定说明.md'}")
    elif step == "prepare":
        s = res["scope"]
        print(f"被引网页 {s['all']} 个，代理评级为 A、B 的 {res['pages']} 个要做页面判定，其中双人标注 {res['double']} 个；"
              f"主标注 {res['主标注']} 个，副标注 {res['副标注']} 个。各层的分配见 {out / '标注分配.md'}")
    elif step == "kappa":
        print(f"双人标注 {res['n']} 个网页：内容类型 κ = {P._num(res['kappa_type'])}，"
              f"页面判定 κ = {P._num(res['kappa_grade'])}。{res['decision']}")
        print(f"有分歧的网页 {res['disagreements']} 个，已写入 {out / '裁决.xlsx'}")
        if res["dropped"]:
            print(f"有 {len(res['dropped'])} 个网页的材料或标注改过，原来的裁决没有沿用，详见 {out / '一致性.md'}")
    elif step == "finalize":
        print(f"网页 {res['pages']} 个：严格口径错配 {res['strict_pages']} 个，宽口径错配 {res['broad_pages']} 个；"
              f"采纳判定表 {res['adoption_rows']} 行。")
        if res["pending_domain"] or res["uncovered_citations"] or res["adoption_dropped"] or res["proxy_changed"]:
            print(f"有 {res['pending_domain']} 个网页的代理评级没定下来、{res['proxy_changed']} 个网页的代理评级在 prepare 之后变了、"
                  f"{res['uncovered_citations']} 条引用不在标注范围内、{res['adoption_dropped']} 行采纳判定没有沿用，"
                  f"详见 {out / '定稿检查.md'}")
    elif step == "report":
        print(f"报告：{res}")
        text = Path(res).read_text(encoding="utf-8")
        if "> 注意：" in text:
            print("报告开头有过期提示，请先看一眼。")
    if hint:
        print("下一步：" + NEXT[step])


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=str(C.DATA_DIR), help="队员填好的记录表所在目录（默认 data/pilot）")
    common.add_argument("--out-dir", default=str(C.OUT_DIR), help="输出目录（默认 data/pilot/out）")
    ap = argparse.ArgumentParser(prog="python -m analysis.pilot", description="GEO 预实验数据处理")
    sub = ap.add_subparsers(dest="step", required=True)
    sub.add_parser("inbox", parents=[common], help="把收件箱（data/pilot/inbox）里交回的文件放到位")
    sub.add_parser("merge", parents=[common], help="合并记录表，检查缺漏")
    sub.add_parser("supplement", parents=[common], help="对照表查不到等级的网站列成补定表，两人各补一半")
    p = sub.add_parser("prepare", parents=[common], help="按网页去重，只留代理评级为 A、B 的网页，抽双人标注样本，生成标注工作簿")
    p.add_argument("--force", action="store_true", help="覆盖已有的标注工作簿（已经填的会丢）")
    sub.add_parser("kappa", parents=[common], help="算双人标注一致性，生成裁决表")
    sub.add_parser("finalize", parents=[common], help="定稿标签，算评级错配，生成采纳判定表")
    p = sub.add_parser("report", parents=[common], help="生成预实验分析报告")
    p.add_argument("--bootstrap", type=int, default=C.BOOTSTRAP_B, help=f"bootstrap 次数（默认 {C.BOOTSTRAP_B}）")
    p = sub.add_parser("demo", help="用模拟数据把六步跑一遍")
    p.add_argument("dir", nargs="?", help="放模拟数据的空目录（默认新建一个临时目录）")
    args = ap.parse_args(argv)

    if args.step == "demo":
        from .simulate import run_demo
        work = args.dir or tempfile.mkdtemp(prefix="geo_pilot_demo_")
        out, steps = run_demo(work)
        for step in ("merge", "supplement", "prepare", "kappa", "finalize", "report"):
            print(f"[{step}]")
            _show(step, steps[step], out, hint=False)
        print(f"\n模拟数据和输出都在 {work}")
        return
    if args.step == "inbox":
        from .inbox import sort_inbox
        res = sort_inbox(Path(args.data_dir) / "inbox", args.data_dir, args.out_dir)
        for name, kind, dest, rep in res["moved"]:
            print(f"收到{kind}：{name} → {dest}" + ("（替换了旧的一份）" if rep else ""))
        for name, kind, dest in res["duplicates"]:
            print(f"重复，已删：{name}")
        for name, kind, why in res["held"] + res["left"]:
            print(f"没处理：{name}（{kind}）：{why}")
        if not any(res.values()):
            print("收件箱是空的。")
        return
    if args.step == "merge":
        res = P.merge(args.data_dir, args.out_dir)
    elif args.step == "supplement":
        res = P.supplement(args.out_dir)
    elif args.step == "prepare":
        res = P.prepare(args.out_dir, force=args.force)
    elif args.step == "kappa":
        res = P.kappa(args.out_dir)
    elif args.step == "finalize":
        res = P.finalize(args.out_dir)
    else:
        res = P.report(args.out_dir, b=args.bootstrap)
    _show(args.step, res, args.out_dir)


if __name__ == "__main__":
    main()

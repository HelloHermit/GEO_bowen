"""收件箱：项目负责人把组员交回的文件都拖进 data/pilot/inbox/，这里按内容认出是什么，放到脚本要读的位置。

认得的 Excel：记录表、补定表、标注工作簿、裁决表、采纳判定表、沙盒评分表（文件名带 dev_primary 这类字样）。
飞书下载时文件名常被加上“(1)”，所以补定表和标注工作簿按说明页的标题认，不按文件名认。
别的文件（Word、PDF、压缩包）和认不出的 Excel 留在收件箱里，写进收件记录，由 Claude 手动看。
文件名带“测试”或 test 的，沙盒最终批次跑完之前一律不打开（测试集不能经过这里，见 AGENTS.md 规则 3）。
"""
import hashlib
import re
import shutil
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

from . import config as C

INBOX = C.DATA_DIR / "inbox"
SANDBOX = C.REPO / "sandbox"
LOG_NAME = "收件记录.md"
SKIP = {"README.md", ".gitkeep"}
TEST_WORDS = ("测试", "test")
SCORING_NAME = re.compile(r"(dev|test)_(primary|secondary|adjudication)")
SUPP_TITLE = re.compile(r"补定表（第\s*(\d+)\s*批，(建模|写作与文献)）")
ANNOT_TITLE = re.compile(r"标注工作簿（(主标注|副标注|试标)）")
# 填好的表要和仓库里已有的那份比一比：新来的填得更少，多半是旧版本，不替换
FILLED_KINDS = {"补定表": "补定", "标注工作簿": "页面", "裁决表": "裁决", "采纳判定表": "采纳判定", "沙盒评分表": "人工评分"}


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _filled(path, sheet):
    """工作表里非空单元格的个数，用来判断哪一份填得更多。"""
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb[sheet] if sheet in wb.sheetnames else wb.worksheets[0]
        return sum(1 for row in ws.iter_rows(values_only=True) for v in row
                   if v is not None and str(v).strip() != "")
    finally:
        wb.close()


def classify(path, data_dir, out_dir, sandbox_dir, test_open=False):
    """认出一个文件是什么。返回 (类别, 目标路径或 None, 说明)。目标为 None 的留在收件箱。"""
    path = Path(path)
    low = path.name.lower()
    scoring = SCORING_NAME.search(low)
    if any(w in low for w in TEST_WORDS) and not (test_open and scoring and scoring.group(1) == "test"):
        return "测试集嫌疑", None, "文件名带“测试”或 test，没有打开；测试集不能放进仓库，请负责人确认后删除"
    if path.suffix.lower() != ".xlsx":
        return "其他文件", None, "不是 Excel，留给 Claude 手动看"
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception as e:  # 坏文件、加密文件、改了后缀的文件
        return "打不开", None, f"Excel 打不开（{type(e).__name__}），请让交的人重新导出"
    try:
        sheets = set(wb.sheetnames)
        title = ""
        if "说明" in sheets:
            title = str(wb["说明"].cell(row=1, column=1).value or "")
    finally:
        wb.close()
    if {"回答记录", "引用记录"} <= sheets:
        if path.name.startswith("练习"):
            return "练习记录", Path(data_dir) / "practice" / path.name, "练习记录，不进正式数据"
        return "记录表", Path(data_dir) / path.name, ""
    if "补定" in sheets:
        m = SUPP_TITLE.search(title)
        if not m:
            return "认不出", None, "补定表说明页的标题被改过，认不出批次和角色"
        return "补定表", Path(out_dir) / f"补定_第{int(m.group(1))}批_{m.group(2)}.xlsx", ""
    if "页面" in sheets:
        m = ANNOT_TITLE.search(title)
        if not m:
            return "认不出", None, "标注工作簿说明页的标题被改过，认不出是谁的"
        if m.group(1) == "试标":
            return "试标表", Path(data_dir) / "trial" / path.name, "试标表，不进正式数据"
        return "标注工作簿", Path(out_dir) / f"标注_{m.group(1)}.xlsx", ""
    if "裁决" in sheets:
        return "裁决表", Path(out_dir) / "裁决.xlsx", ""
    if "采纳判定" in sheets:
        return "采纳判定表", Path(out_dir) / "采纳判定.xlsx", ""
    if "人工评分" in sheets:
        if not scoring:
            return "认不出", None, "沙盒评分表的文件名被改过，认不出是哪一份（应含 dev_primary、dev_secondary 这类字样）"
        return "沙盒评分表", Path(sandbox_dir) / "scoring" / f"{scoring.group(1)}_{scoring.group(2)}.xlsx", ""
    return "认不出", None, "Excel 里没有认得的工作表"


def sort_inbox(inbox=INBOX, data_dir=C.DATA_DIR, out_dir=C.OUT_DIR, sandbox_dir=SANDBOX):
    """把收件箱里认得的文件放到位。返回 dict：moved、duplicates、held、left，并在 out_dir 的收件记录里追加一段。"""
    inbox, out_dir = Path(inbox), Path(out_dir)
    test_open = (Path(sandbox_dir) / "runs" / "test_final.done").exists()
    items = []
    if inbox.exists():
        for p in sorted(inbox.iterdir()):
            if p.is_dir() or p.name in SKIP or p.name.startswith((".", "~$")):
                continue
            items.append((p, *classify(p, data_dir, out_dir, sandbox_dir, test_open)))
    by_dest = {}
    for p, kind, dest, why in items:
        if dest is not None:
            by_dest.setdefault(dest, []).append(p)

    moved, duplicates, held, left = [], [], [], []
    for p, kind, dest, why in items:
        if dest is None:
            left.append((p.name, kind, why))
            continue
        if len(by_dest[dest]) > 1:
            held.append((p.name, kind, f"和 {'、'.join(x.name for x in by_dest[dest] if x != p)} 是同一份表，请只留一个版本"))
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            if _sha(dest) == _sha(p):
                p.unlink()
                duplicates.append((p.name, kind, dest))
                continue
            sheet = FILLED_KINDS.get(kind)
            if sheet and _filled(p, sheet) < _filled(dest, sheet):
                held.append((p.name, kind, f"比仓库里的 {dest.name} 填得少，可能是旧版本，没有替换"))
                continue
        replaced = dest.exists()
        shutil.move(str(p), str(dest))
        moved.append((p.name, kind, dest, replaced))

    res = {"moved": moved, "duplicates": duplicates, "held": held, "left": left}
    if items:
        _log(out_dir, res)
    return res


def _log(out_dir, res):
    out_dir.mkdir(parents=True, exist_ok=True)
    L = [f"## {datetime.now():%Y-%m-%d %H:%M}", ""]
    L += [f"- 收到{kind}：{name} → {dest.name}" + ("（替换了旧的一份）" if rep else "") for name, kind, dest, rep in res["moved"]]
    L += [f"- 重复，已删：{name}（和 {dest.name} 一样）" for name, kind, dest in res["duplicates"]]
    L += [f"- 没放进去：{name}（{kind}）：{why}" for name, kind, why in res["held"]]
    L += [f"- 留在收件箱：{name}（{kind}）：{why}" for name, kind, why in res["left"]]
    path = out_dir / LOG_NAME
    old = path.read_text(encoding="utf-8") if path.exists() else "# 收件记录\n\n"
    path.write_text(old.rstrip("\n") + "\n\n" + "\n".join(L) + "\n", encoding="utf-8")

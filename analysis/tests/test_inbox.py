"""收件箱：按内容认文件、放到位，测试集嫌疑文件不打开，旧版本不覆盖新版本。"""
import pandas as pd
from openpyxl import Workbook, load_workbook

from analysis.pilot import config as C
from analysis.pilot import workbooks as W
from analysis.pilot.inbox import classify, sort_inbox


def _dirs(tmp_path):
    d = {k: tmp_path / k for k in ("inbox", "data", "out", "sandbox")}
    for p in d.values():
        p.mkdir()
    return d


def _record(path):
    wb = Workbook()
    wb.active.title = "说明"
    for name in ("回答记录", "引用记录"):
        wb.create_sheet(name)
    wb.save(path)


def _annotation(path, role="主标注", filled=0):
    pages = pd.DataFrame([{c: "" for c in W.ANNOT_AUTO} for _ in range(3)])
    pages["页面编号"] = ["P0001", "P0002", "P0003"]
    W.write_annotation_workbook(path, pages, role)
    if filled:
        wb = load_workbook(path)
        ws = wb["页面"]
        col = {c.value: c.column for c in ws[1]}
        for r in range(2, 2 + filled):
            ws.cell(row=r, column=col["页面能否打开"]).value = "是"
        wb.save(path)


def _supplement(path, batch=1, role="建模"):
    rows = pd.DataFrame([{"补定编号": f"{batch}-001", "类型": "网站", "主域名": "a.example", "补定键": "a.example"}])
    W.write_supplement_workbook(path, rows, role, batch)


def _scoring(path):
    wb = Workbook()
    wb.active.title = "人工评分"
    wb.save(path)


def test_files_are_recognised_by_content(tmp_path):
    d = _dirs(tmp_path)
    _record(d["inbox"] / "张三_R1.xlsx")
    _supplement(d["inbox"] / "补定_第1批_建模(1).xlsx")
    _annotation(d["inbox"] / "工作簿 (2).xlsx", "副标注")
    _annotation(d["inbox"] / "试标工作簿_1027.xlsx", "试标")
    _scoring(d["inbox"] / "dev_primary (1).xlsx")
    (d["inbox"] / "开发集批注.docx").write_bytes(b"not really a docx")
    (d["inbox"] / "README.md").write_text("说明", encoding="utf-8")
    res = sort_inbox(d["inbox"], d["data"], d["out"], d["sandbox"])
    got = {name: dest for name, kind, dest, rep in res["moved"]}
    assert got["张三_R1.xlsx"] == d["data"] / "张三_R1.xlsx"
    assert got["补定_第1批_建模(1).xlsx"] == d["out"] / "补定_第1批_建模.xlsx"
    assert got["工作簿 (2).xlsx"] == d["out"] / "标注_副标注.xlsx"
    assert got["试标工作簿_1027.xlsx"] == d["data"] / "trial" / "试标工作簿_1027.xlsx"
    assert got["dev_primary (1).xlsx"] == d["sandbox"] / "scoring" / "dev_primary.xlsx"
    assert [x[0] for x in res["left"]] == ["开发集批注.docx"]
    assert (d["inbox"] / "README.md").exists() and (d["out"] / "收件记录.md").exists()


def test_test_set_files_are_not_opened(tmp_path):
    d = _dirs(tmp_path)
    bogus = d["inbox"] / "测试集_v2.xlsx"
    bogus.write_bytes(b"not an excel file")          # 打开就会报错：没报错说明没打开
    kind, dest, why = classify(bogus, d["data"], d["out"], d["sandbox"])
    assert kind == "测试集嫌疑" and dest is None
    _scoring(d["inbox"] / "test_primary.xlsx")
    res = sort_inbox(d["inbox"], d["data"], d["out"], d["sandbox"])
    assert {x[0] for x in res["left"]} == {"测试集_v2.xlsx", "test_primary.xlsx"} and not res["moved"]
    (d["sandbox"] / "runs").mkdir()
    (d["sandbox"] / "runs" / "test_final.done").write_text("", encoding="utf-8")
    res = sort_inbox(d["inbox"], d["data"], d["out"], d["sandbox"])   # 最终批次跑完后才收测试集评分表
    assert [x[0] for x in res["moved"]] == ["test_primary.xlsx"] and [x[0] for x in res["left"]] == ["测试集_v2.xlsx"]


def test_older_or_duplicate_versions_do_not_overwrite(tmp_path):
    d = _dirs(tmp_path)
    _annotation(d["out"] / "标注_主标注.xlsx", filled=3)
    _annotation(d["inbox"] / "标注_主标注.xlsx", filled=1)      # 填得更少：多半是旧版本
    res = sort_inbox(d["inbox"], d["data"], d["out"], d["sandbox"])
    assert res["held"] and not res["moved"]
    assert (d["inbox"] / "标注_主标注.xlsx").exists()
    (d["inbox"] / "标注_主标注.xlsx").unlink()
    (d["inbox"] / "标注_主标注 (1).xlsx").write_bytes((d["out"] / "标注_主标注.xlsx").read_bytes())
    res = sort_inbox(d["inbox"], d["data"], d["out"], d["sandbox"])   # 一模一样的：删掉重复
    assert res["duplicates"] and not (d["inbox"] / "标注_主标注 (1).xlsx").exists()


def test_two_versions_of_one_file_wait_for_the_lead(tmp_path):
    d = _dirs(tmp_path)
    _supplement(d["inbox"] / "补定_第1批_建模.xlsx")
    _supplement(d["inbox"] / "补定_第1批_建模(1).xlsx")
    res = sort_inbox(d["inbox"], d["data"], d["out"], d["sandbox"])
    assert len(res["held"]) == 2 and not res["moved"]

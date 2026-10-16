"""端到端测试：用模拟数据跑一遍五个步骤，再检查各种出错的情形。"""
import json
import shutil

import pytest
from openpyxl import load_workbook

from analysis.pilot import config as C
from analysis.pilot import pipeline as P
from analysis.pilot import simulate as S
from analysis.pilot import workbooks as W


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    work = tmp_path_factory.mktemp("demo")
    out, steps = S.run_demo(work, b=200)
    return work, out, steps


def _copy_out(demo, tmp_path):
    out = tmp_path / "out"
    shutil.copytree(demo[1], out)
    return out


# ---------- 单元 ----------

def test_parse_answer_id():
    assert P.parse_answer_id("R1-张三-m-r1-豆包-网页") == {
        "轮次": "R1", "成员": "张三", "题号": "M-R1", "平台": "豆包", "界面": "网页"}
    assert P.parse_answer_id("交叉-李四-F-K2-deepseek-网页")["平台"] == "DeepSeek"
    assert P.parse_answer_id("R1-张三-M-R1-豆包") is None


def test_mismatch_flags():
    assert P.mismatch_flags("A", "商讯、企业资讯或推广", "C") == (1, 1)
    assert P.mismatch_flags("A", "原创新闻", "A") == (0, 0)
    assert P.mismatch_flags("B", "转载或转述", "C") == (0, 1)
    assert P.mismatch_flags("C", "商讯、企业资讯或推广", "D") == (0, 0)
    assert P.mismatch_flags("A", C.OTHER_TYPE, "") == (0, None)
    assert P.mismatch_flags("待定", "原创新闻", "A") == (None, None)
    assert P.mismatch_flags(C.BY_ACCOUNT, "入驻号或自媒体文章", "C") == (None, None)
    assert P.mismatch_flags("A", "原创新闻", "A", opened=False) == (None, None)


def test_sample_row_detection():
    sample = {"回答编号": "R1-甲-M-R1-豆包-网页", "回答全文": C.SAMPLE_ANSWER, "异常说明": "示例行，可删除"}
    reused = dict(sample, 回答全文="真实回答……")       # 示例行被改成了真实记录，忘了删“示例行”字样
    assert W._is_sample(sample) and not W._is_sample(reused)
    assert W._is_sample({"标题": "（示例）甲状腺结节", "备注": "示例行，可删除"})
    assert not W._is_sample({"标题": "真实标题", "备注": "示例行，可删除"})
    assert W._text(float("nan")) == "" and W._text(3.0) == "3" and W._text(None) == ""


# ---------- 五个步骤 ----------

def test_merge_counts_and_planted_errors(demo):
    m = demo[2]["merge"]
    assert m["answers"] == 209                       # 计划 210 个，模拟时故意少记一个
    issues = m["issues"]
    assert issues["计划里有、但没有记录的回答"][0] == "队员乙 缺 1 个"
    assert any("引用数" in k for k in issues)
    assert any("序号" in k for k in issues)
    assert len(issues) == 3


def test_answers_and_citations(demo):
    out = demo[1]
    a = P._read(out / "answers.csv")
    assert set(a["成员"]) == set(S.NAMES.values())
    assert set(a["轮次"]) == {"R1", "R2", "交叉"} and set(a["平台"]) == set(C.PLATFORMS)
    assert (a["领域"] != "").all() and (a["问题"] != "").all() and (a["耗时（分钟）"] != "").all()
    assert not a["回答全文"].str.contains(C.SAMPLE_ANSWER).any()
    c = P._read(out / "citations.csv")
    assert c["引用编号"].is_unique and "采集备注" in c.columns
    assert not c["规范网址"].str.contains("utm_|spm=|chksm=|scene=").any()
    p = P._read(out / "pages.csv")
    assert p["规范网址"].is_unique and len(p) == c["规范网址"].nunique()


def test_double_annotation_sample_is_hidden(demo):
    out = demo[1]
    p = P._read(out / "pages.csv")
    share = (p["分配给"] == "双方").mean()
    assert 0.15 < share < 0.3
    assert (p.groupby("分层")["分配给"].apply(lambda s: (s == "双方").sum()) >= 1).all()
    for who in ("主标注", "副标注"):
        ws = load_workbook(out / f"标注_{who}.xlsx", read_only=True)["页面"]
        header = [c.value for c in next(ws.iter_rows(max_row=1))]
        assert "分配给" not in header and "双人标注" not in header


def test_kappa_and_finalize(demo):
    out, steps = demo[1], demo[2]
    k = json.loads((out / "kappa.json").read_text(encoding="utf-8"))
    assert k["n"] == steps["prepare"]["double"] and 0.5 < k["kappa_type"] <= 1
    f = P._read(out / "pages_final.csv")
    assert set(f["标签来源"]) == {"单人", "双人一致", "裁决"}
    assert (f["内容类型"] != "").all()
    assert set(f["错配（严格口径）"]) <= {"0", "1", ""}
    fin = steps["finalize"]
    assert fin["strict_pages"] >= C.STRICT_CASES_MIN and fin["adoption_rows"] > 0
    assert "demo-zixun.example" in (out / "定稿检查.md").read_text(encoding="utf-8")


def test_report(demo):
    text = (demo[1] / "预实验分析报告.md").read_text(encoding="utf-8")
    for h in ("## 1.", "## 2.", "## 3.", "## 4.", "## 5.", "## 决策汇总"):
        assert h in text
    assert S.NOTE in text and "nan" not in text


def test_report_before_labels(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    (out / "citations_final.csv").unlink()
    text = P.report(out, b=50).read_text(encoding="utf-8")
    assert "第 4、5 部分暂缺" in text and "## 4." not in text


# ---------- 出错和重跑 ----------

def test_prepare_will_not_overwrite(demo):
    with pytest.raises(SystemExit):
        P.prepare(demo[1])


def test_kappa_requires_complete_annotation(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    path = out / "标注_副标注.xlsx"
    wb = load_workbook(path)
    ws = wb["页面"]
    col = {c.value: c.column for c in ws[1]}
    ws.cell(row=2, column=col["内容类型"]).value = None
    wb.save(path)
    with pytest.raises(SystemExit, match="副标注还有 1 个网页"):
        P.kappa(out)


def test_finalize_requires_adjudication(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    path = out / "裁决.xlsx"
    wb = load_workbook(path)
    ws = wb["裁决"]
    col = {c.value: c.column for c in ws[1]}
    for name in ("裁决·域名级（人工修正）", "裁决·内容类型", "裁决·内容级等级"):
        ws.cell(row=2, column=col[name]).value = None
    wb.save(path)
    with pytest.raises(SystemExit, match="没裁决完"):
        P.finalize(out)


def test_rerun_keeps_filled_work(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    adj_before = W.read_adjudication_workbook(out / "裁决.xlsx")
    adopt_before = W.read_adoption_workbook(out / "采纳判定.xlsx")
    P.kappa(out)
    P.finalize(out)
    adj_after = W.read_adjudication_workbook(out / "裁决.xlsx")
    adopt_after = W.read_adoption_workbook(out / "采纳判定.xlsx")
    assert adj_after["裁决·内容类型"].tolist() == adj_before["裁决·内容类型"].tolist()
    assert adopt_after["采纳情况"].tolist() == adopt_before["采纳情况"].tolist()
    assert (adopt_after["采纳情况"] != "").all()


def test_merge_flags_deleted_answer(demo, tmp_path):
    data = tmp_path / "记录表"
    shutil.copytree(demo[0] / "记录表", data)
    path = data / "队员甲_R1.xlsx"
    wb = load_workbook(path)
    ws = wb["回答记录"]
    aid = ws.cell(row=3, column=1).value
    ws.delete_rows(3)
    wb.save(path)
    res = P.merge(data, tmp_path / "out")
    assert aid in res["issues"]["计划里有、但没有记录的回答"]
    assert "引用找不到对应的回答" in res["issues"]


def test_merge_duplicate_file(demo, tmp_path):
    data = tmp_path / "记录表"
    shutil.copytree(demo[0] / "记录表", data)
    shutil.copy(data / "队员甲_R2.xlsx", data / "队员甲_R2（副本）.xlsx")
    res = P.merge(data, tmp_path / "out")
    assert res["answers"] == demo[2]["merge"]["answers"]
    assert res["citations"] == demo[2]["merge"]["citations"]
    assert any("重复出现、内容相同" in k for k in res["notes"])
    assert not any("序号重复" in k for k in res["issues"])


def test_demo_refuses_real_data_dir(tmp_path):
    with pytest.raises(SystemExit):
        S.run_demo(C.DATA_DIR / "out")
    (tmp_path / "x.txt").write_text("别的东西", encoding="utf-8")
    with pytest.raises(SystemExit):
        S.run_demo(tmp_path)

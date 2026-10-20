"""端到端测试：用模拟数据跑一遍五个步骤，再检查各种出错和重跑的情形。

“评审”开头的注释对应 Codex 对分析脚本的第二轮评审（2026-10-17）里的条目。
"""
import json
import shutil
from datetime import datetime, time

import pandas as pd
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


def _copy_demo(demo, tmp_path):
    """记录表和输出都拷一份，在副本上改。"""
    data = tmp_path / "记录表"
    shutil.copytree(demo[0] / "记录表", data)
    return data, _copy_out(demo, tmp_path)


def _edit(path, sheet, fn):
    """打开工作簿，对 sheet 调用 fn(ws, col)，保存；col 是 {表头: 列号}。返回 fn 的返回值。"""
    wb = load_workbook(path)
    ws = wb[sheet]
    col = {c.value: c.column for c in ws[1]}
    res = fn(ws, col)
    wb.save(path)
    return res


def _row_of(ws, col, key_col, key):
    for r in range(2, ws.max_row + 1):
        if ws.cell(row=r, column=col[key_col]).value == key:
            return r
    raise KeyError(key)


def _set_row(path, sheet, key_col, key, values):
    def fn(ws, col):
        r = _row_of(ws, col, key_col, key)
        for k, v in values.items():
            ws.cell(row=r, column=col[k]).value = v
    _edit(path, sheet, fn)


def _set_page(out, who, pid, values):
    _set_row(out / f"标注_{who}.xlsx", "页面", "页面编号", pid, values)


def _set_adj(out, pid, values):
    _set_row(out / "裁决.xlsx", "裁决", "页面编号", pid, values)


def _opened_double_page(out):
    """一个两人都标了“能打开”、内容类型不是“无法打开或其他”的双人标注网页。"""
    pages = P._read(out / "pages.csv")
    ids = set(pages.loc[pages["分配给"] == "双方", "页面编号"])
    a, b = (W.read_annotation_workbook(out / f"标注_{w}.xlsx").set_index("页面编号") for w in P.ROLES)
    for pid in sorted(ids):
        if all(x.loc[pid, "页面能否打开"] == "是" and x.loc[pid, "内容类型"] != C.OTHER_TYPE for x in (a, b)):
            return pid, a.loc[pid], b.loc[pid]
    raise AssertionError("模拟数据里找不到合适的网页")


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


# 评审·会算错 11：混用时间写法
@pytest.mark.parametrize("start,end,expected", [
    ("19:00", "2026-10-21 19:05", (5.0, None, None)),
    (time(19, 0), datetime(2026, 10, 21, 19, 5), (5.0, None, None)),
    ("10-21 19:00", "2026-10-21 19:05", (5.0, None, None)),
    ("１９：００", "19:04", (4.0, None, None)),
    ("2026-10-21 23:58", "00:03", (5.0, None, "过了午夜")),
    ("23:58", "00:03", (5.0, None, "过了午夜")),
    (datetime(2026, 10, 21, 19, 5), datetime(2026, 10, 21, 19, 0), (None, "结束时间早于开始时间", None)),
    ("2026-10-21 19:00", "2026-10-22 19:05", (1445.0, "超时", None)),
    ("", "19:05", (None, "没填开始或结束时间", None)),
    ("晚上七点", "19:05", (None, "开始或结束时间的写法读不出来", None)),
])
def test_duration(start, end, expected):
    assert P._duration(start, end) == expected


# 评审·可以改进 1：“无法判断”不进比例的分母，另给上下界
def test_adoption_share_uses_determinable_records():
    ad = pd.DataFrame({"引用编号": ["a", "b", "c"], "采纳情况": [C.ADOPTED, "无法判断", ""]})
    text = "\n".join(P._adoption_lines(ad))
    assert "已判 2 条" in text and "还有 1 条没判" in text
    assert "能判断的 1 条里，复述了品牌或主张的占 100.0%" in text and "50.0%–100.0%" in text
    bad = pd.DataFrame({"引用编号": ["a"], "采纳情况": ["复述"]})
    assert "不是选项里的值" in "\n".join(P._adoption_lines(bad))
    assert "不需要判定" in P._adoption_lines(bad.iloc[:0])[0]


# 评审·会算错 7：每题条数的分母是完成的题数，包括没有 A/B 引用的题
def test_sample_size_counts_questions_without_ab_citations():
    r1 = pd.DataFrame({"题号": ["Q1"] * 4, "错配（宽口径）": [1.0, 1.0, 0.0, 0.0]})
    text = "\n".join(P._sample_size_lines(r1, n_q=2))
    assert "m = 2.0" in text and "约 193 道题" in text
    assert "ρ 算不出" in text                       # 评审·可以改进 4：ρ 估计不了要写明


# 评审·可以改进 4：p 为 0 或 1 时给出规划值，不静默消失
def test_planning_p_edge_cases():
    assert P._planning_p(0.2, 10) == (0.2, None)
    p, why = P._planning_p(0.0, 100)
    assert p == pytest.approx(0.03) and "3/n" in why
    p, why = P._planning_p(0.0, 2)
    assert p == 0.5 and "最保守" in why
    assert P._planning_p(1.0, 100)[0] == pytest.approx(0.97)
    assert P._planning_p(1.0, 4)[0] == 0.5
    two = pd.DataFrame({"题号": ["Q1", "Q2"], "错配（宽口径）": [0.0, 0.0]})
    text = "\n".join(P._sample_size_lines(two, n_q=2))
    assert "最保守" in text and "道题" in text


# 评审·可以改进 3：退化的区间要标出来
def test_ci_text_marks_degenerate_intervals():
    assert P._ci_text(0.0, 0.0, 0.0, 30) == ("退化（上界约 10.0%）", True)
    assert P._ci_text(1.0, 1.0, 1.0, 30) == ("退化（下界约 90.0%）", True)
    assert P._ci_text(0.2, 0.1, 0.3, 30) == ("10.0%–30.0%", False)
    assert P._kappa_decision([float("nan"), float("nan")]).startswith("算不出 κ")


def test_write_all_leaves_old_files_when_a_write_fails(tmp_path):
    (tmp_path / "a.csv").write_text("old", encoding="utf-8")

    def boom(path):
        raise ValueError("写到一半出错")

    with pytest.raises(ValueError):
        P._write_all(tmp_path, {"a.csv": P._text_writer("new"), "b.xlsx": boom})
    assert (tmp_path / "a.csv").read_text(encoding="utf-8") == "old"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv"]


# ---------- 五个步骤 ----------

def test_merge_counts_and_planted_errors(demo):
    m = demo[2]["merge"]
    assert m["answers"] == 299                       # 计划 300 个，模拟时故意少记一个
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
    assert not c["规范网址"].str.contains("utm_|spm=|share_|chksm=|scene=").any()
    p = P._read(out / "pages.csv")
    assert p["规范网址"].is_unique and len(p) == c["规范网址"].nunique()


def test_double_annotation_sample_is_hidden(demo):
    out = demo[1]
    p = P._read(out / "pages.csv")
    share = (p["分配给"] == "双方").mean()
    assert 0.15 < share < 0.3
    assert (p.groupby("分层")["分配给"].apply(lambda s: (s == "双方").sum()) >= 1).all()
    for who in P.ROLES:
        ws = load_workbook(out / f"标注_{who}.xlsx", read_only=True)["页面"]
        header = [c.value for c in next(ws.iter_rows(max_row=1))]
        assert "分配给" not in header and "双人标注" not in header


# 评审·可以改进 2：写明分层归属规则，报告各层实际网页数和双标数
def test_allocation_note(demo):
    text = (demo[1] / "标注分配.md").read_text(encoding="utf-8")
    assert "第一次出现" in text and "| 豆包·医疗 |" in text and "不要发给标注员" in text


def test_kappa_and_finalize(demo):
    out, steps = demo[1], demo[2]
    k = json.loads((out / "kappa.json").read_text(encoding="utf-8"))
    assert k["n"] == steps["prepare"]["double"] and 0.5 < k["kappa_type"] <= 1
    assert set(k["inputs"]) == {"pages.csv", "双人标注"}
    f = P._read(out / "pages_final.csv")
    assert set(f["标签来源"]) == {"单人", "双人一致", "裁决"}
    assert (f["内容类型"] != "").all()
    assert set(f["错配（严格口径）"]) <= {"0", "1", ""}
    fin = steps["finalize"]
    assert fin["strict_pages"] >= C.STRICT_CASES_MIN and fin["adoption_rows"] > 0
    assert "demo-zixun.example" in (out / "定稿检查.md").read_text(encoding="utf-8")
    assert not list(out.glob("*.tmp.*"))              # 没有留下临时文件


def test_report(demo):
    text = (demo[1] / "预实验分析报告.md").read_text(encoding="utf-8")
    for h in ("## 1.", "## 2.", "## 3.", "## 4.", "## 5.", "## 决策汇总"):
        assert h in text
    assert S.NOTE in text and "nan" not in text and "过期" not in text
    assert "能判断的" in text and "页面能否打开一致率" in text


def test_report_before_labels(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    (out / "citations_final.csv").unlink()
    text = P.report(out, b=50).read_text(encoding="utf-8")
    assert "第 4、5 部分暂缺" in text and "## 4." not in text


# ---------- 标注和裁决的检查 ----------

def test_prepare_will_not_overwrite(demo):
    with pytest.raises(SystemExit):
        P.prepare(demo[1])


def test_kappa_requires_complete_annotation(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    _edit(out / "标注_副标注.xlsx", "页面", lambda ws, col: setattr(ws.cell(row=2, column=col["内容类型"]), "value", None))
    with pytest.raises(SystemExit, match="副标注：“内容类型”没填"):
        P.kappa(out)


# 评审·会算错 2：枚举值写法不对、必填项漏填，要挡下来
def test_kappa_rejects_values_outside_options(demo, tmp_path):
    out = _copy_out(demo, tmp_path)

    def fn(ws, col):
        ws.cell(row=2, column=col["内容类型"]).value = "商讯，企业资讯或推广"     # 顿号写成了逗号
        ws.cell(row=3, column=col["页面能否打开"]).value = None
    _edit(out / "标注_主标注.xlsx", "页面", fn)
    for step in (P.kappa, P.finalize):
        with pytest.raises(SystemExit) as e:
            step(out)
        msg = str(e.value)
        assert "主标注：“内容类型”没填或不在选项里" in msg and "商讯，企业资讯或推广" in msg
        assert "主标注：“页面能否打开”没填" in msg


def test_annotation_rows_must_match_pages(demo, tmp_path):
    """标注员排序时只选了几列，页面编号和链接错开了。"""
    out = _copy_out(demo, tmp_path)

    def fn(ws, col):
        a, b = (ws.cell(row=r, column=col["链接"]) for r in (2, 3))
        a.value, b.value = b.value, a.value
    _edit(out / "标注_主标注.xlsx", "页面", fn)
    with pytest.raises(SystemExit, match="链接和页面编号对不上"):
        P.kappa(out)


def test_finalize_requires_adjudication(demo, tmp_path):
    out = _copy_out(demo, tmp_path)

    def fn(ws, col):
        for name in ("裁决·域名级（人工修正）", "裁决·内容类型", "裁决·内容级等级"):
            ws.cell(row=2, column=col[name]).value = None
    _edit(out / "裁决.xlsx", "裁决", fn)
    with pytest.raises(SystemExit, match="没裁决完"):
        P.finalize(out)


# 评审·会算错 3：页面能否打开也要裁决，并和裁决后的标签一致
def test_open_status_is_adjudicated(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    pid = _opened_double_page(out)[0]
    _set_page(out, "主标注", pid, {"页面能否打开": "否", "内容类型": C.OTHER_TYPE, "内容级等级": None,
                                "域名级（人工修正）": None})
    _set_page(out, "副标注", pid, {"页面能否打开": "是", "内容类型": "商讯、企业资讯或推广", "内容级等级": "C",
                                "域名级（人工修正）": None})
    P.kappa(out)
    adj = W.read_adjudication_workbook(out / "裁决.xlsx").set_index("页面编号")
    assert adj.loc[pid, "裁决·页面能否打开"] == ""
    _set_adj(out, pid, {"裁决·内容类型": "商讯、企业资讯或推广", "裁决·内容级等级": "C"})
    with pytest.raises(SystemExit, match="没裁决完"):          # 打开状态还没裁
        P.finalize(out)
    _set_adj(out, pid, {"裁决·页面能否打开": "否"})
    with pytest.raises(SystemExit, match="页面打不开"):         # 和裁决的内容类型矛盾
        P.finalize(out)
    _set_adj(out, pid, {"裁决·页面能否打开": "是"})
    P.finalize(out)
    f = P._read(out / "pages_final.csv").set_index("页面编号")
    assert f.loc[pid, "页面能否打开"] == "是" and f.loc[pid, "内容类型"] == "商讯、企业资讯或推广"


# ---------- 重跑 ----------

def test_rerun_keeps_filled_work(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    adj_before = W.read_adjudication_workbook(out / "裁决.xlsx")
    adopt_before = W.read_adoption_workbook(out / "采纳判定.xlsx")
    assert P.kappa(out)["dropped"] == []
    assert P.finalize(out)["adoption_dropped"] == 0
    adj_after = W.read_adjudication_workbook(out / "裁决.xlsx")
    adopt_after = W.read_adoption_workbook(out / "采纳判定.xlsx")
    assert adj_after["裁决·内容类型"].tolist() == adj_before["裁决·内容类型"].tolist()
    assert adopt_after["采纳情况"].tolist() == adopt_before["采纳情况"].tolist()
    assert (adopt_after["采纳情况"] != "").all()


# 评审·会算错 4：标注改了，旧裁决不能套用
def test_changed_labels_drop_old_adjudication(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    adj = W.read_adjudication_workbook(out / "裁决.xlsx")
    row = adj[(adj["副标注·页面能否打开"] == "是") & (adj["副标注·内容类型"] != C.OTHER_TYPE)].iloc[0]
    pid = row["页面编号"]
    grade = next(g for g in C.GRADES if g not in (row["主标注·内容级等级"], row["副标注·内容级等级"]))
    _set_page(out, "副标注", pid, {"内容级等级": grade})
    res = P.kappa(out)
    assert res["dropped"] == [pid]
    new = W.read_adjudication_workbook(out / "裁决.xlsx").set_index("页面编号")
    assert new.loc[pid, "裁决理由"] == "" and new.loc[pid, "裁决·内容级等级"] == ""
    assert (new.drop(index=pid)["裁决理由"] == "模拟裁决").all()
    assert pid in (out / "一致性.md").read_text(encoding="utf-8")


# 评审·会算错 4：pages.csv 换了网页、编号不变
def test_changed_pages_block_old_labels(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    p = P._read(out / "pages.csv")
    p.loc[p["页面编号"] == "P0015", "链接"] = "https://www.example.com/another-page"
    p.to_csv(out / "pages.csv", index=False, encoding="utf-8-sig")
    for step in (P.kappa, P.finalize):
        with pytest.raises(SystemExit, match="链接和页面编号对不上"):
            step(out)


def test_finalize_refuses_when_pages_changed_after_kappa(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    p = P._read(out / "pages.csv")
    p.loc[0, "标题"] = "改过的标题"
    p.to_csv(out / "pages.csv", index=False, encoding="utf-8-sig")
    with pytest.raises(SystemExit, match="pages.csv 变了"):
        P.finalize(out)


# 评审·会算错 4：回答全文改了，旧采纳判定不能套用
def test_bad_wrapper_links_are_listed_in_merge_check(demo, tmp_path):
    # Codex 任务 3：原站参数互相矛盾的包装链接不按原站定级，合并检查里列出来
    data, out = _copy_demo(demo, tmp_path)
    path = sorted(data.glob("*.xlsx"))[0]
    link = "https://page.sm.cn/video?id=7&h=www.people.com.cn&h=www.bilibili.com"

    def fn(ws, col):
        ws.cell(row=3, column=col["链接"]).value = link     # 第 2 行是模板的示例行，合并时跳过
    _edit(path, "引用记录", fn)
    res = P.merge(data, out)
    cites = P._read(out / "citations.csv")
    hit = cites[cites["链接"] == link]
    assert len(hit) == 1
    cid = hit["引用编号"].iloc[0]
    listed = [v for k, v in res["notes"].items() if k.startswith("包装链接")]
    assert listed and listed[0] == [f"{cid}（有几个不一样的 h 参数）"]
    assert hit["注册域名"].iloc[0] == "sm.cn" and hit["域名级（自动）"].iloc[0] == "待定"
    assert "包装链接" in (out / "合并检查.md").read_text(encoding="utf-8")


def test_changed_answer_text_drops_old_adoption(demo, tmp_path):
    data, out = _copy_demo(demo, tmp_path)
    ad = W.read_adoption_workbook(out / "采纳判定.xlsx")
    cid, aid = ad["引用编号"].iloc[0], ad["回答编号"].iloc[0]
    rnd, member = aid.split("-")[:2]
    _set_row(data / f"{member}_{'R2' if rnd == 'R2' else 'R1'}.xlsx", "回答记录", "回答编号", aid,
             {"回答全文": "（改过的回答）完全不同的内容。"})
    P.merge(data, out)
    res = P.finalize(out)
    mine = ad[ad["回答编号"] == aid]
    assert res["adoption_dropped"] == len(mine)
    new = W.read_adoption_workbook(out / "采纳判定.xlsx").set_index("引用编号")
    assert new.loc[cid, "采纳情况"] == ""
    rest = ad[ad["回答编号"] != aid].set_index("引用编号")
    assert (new.loc[rest.index, "采纳情况"] == rest["采纳情况"]).all()


# 评审·会算错 5：重新合并后，报告不能用旧的定稿结果
def test_report_ignores_stale_final(demo, tmp_path):
    data, out = _copy_demo(demo, tmp_path)
    _edit(data / "队员甲_R1.xlsx", "引用记录",
          lambda ws, col: setattr(ws.cell(row=3, column=col["链接"]), "value", "https://www.example.com/corrected"))
    P.merge(data, out)
    text = P.report(out, b=50).read_text(encoding="utf-8")
    assert "定稿结果已经过期（定稿之后重新合并过记录表）" in text and "## 4." not in text
    assert "内容类型 κ" in text                         # 一致性没有过期，照常报告
    assert P.finalize(out)["uncovered_citations"] == 1
    text = P.report(out, b=50).read_text(encoding="utf-8")
    assert "过期" not in text and "## 4." in text


def test_label_edits_after_finalize(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    pages = P._read(out / "pages.csv")
    pid = pages.loc[pages["分配给"] == "主标注", "页面编号"].iloc[0]
    _set_page(out, "主标注", pid, {"备注": "补一句备注"})                   # 不影响结果，不算过期
    assert "过期" not in P.report(out, b=50).read_text(encoding="utf-8")
    cur = W.read_annotation_workbook(out / "标注_主标注.xlsx").set_index("页面编号").loc[pid, "免责声明"]
    _set_page(out, "主标注", pid, {"免责声明": "是" if cur != "是" else "否"})
    text = P.report(out, b=50).read_text(encoding="utf-8")
    assert "定稿结果已经过期（定稿之后改过标注工作簿）" in text
    assert "一致性结果已经过期" not in text                     # 单人标注的网页不影响一致性

    pid, _, b = _opened_double_page(out)
    _set_page(out, "副标注", pid, {"内容级等级": next(g for g in C.GRADES if g != b["内容级等级"])})
    with pytest.raises(SystemExit, match="请先重跑 kappa"):
        P.finalize(out)
    assert "一致性结果已经过期" in P.report(out, b=50).read_text(encoding="utf-8")


# ---------- 合并 ----------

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
    assert any("内容完全相同" in k for k in res["notes"])
    assert not any("内容有出入" in k or "序号重复" in k for k in res["issues"])


# 评审·会算错 1：改过的副本不能当成相同的副本
def test_merge_corrected_duplicate_is_an_issue(demo, tmp_path):
    data = tmp_path / "记录表"
    shutil.copytree(demo[0] / "记录表", data)
    copy = data / "队员甲_R2（副本）.xlsx"
    shutil.copy(data / "队员甲_R2.xlsx", copy)

    def new_link(ws, col):
        ws.cell(row=3, column=col["链接"]).value = "https://www.example.com/new"
        return ws.cell(row=3, column=col["回答编号"]).value

    def new_text(ws, col):
        ws.cell(row=4, column=col["回答全文"]).value = "（改过的回答）"
        return ws.cell(row=4, column=col["回答编号"]).value

    aid_c = _edit(copy, "引用记录", new_link)
    aid_t = _edit(copy, "回答记录", new_text)
    res = P.merge(data, tmp_path / "out")
    items = next(v for k, v in res["issues"].items() if "内容有出入" in k)
    assert any(aid_c in x and "引用不同" in x for x in items)
    assert any(aid_t in x and "回答全文" in x for x in items)
    assert any("内容完全相同" in k for k in res["notes"])          # 其余没改的仍只是说明
    assert "https://www.example.com/new" not in set(P._read(tmp_path / "out" / "citations.csv")["链接"])


# 评审·会算错 8：引用序号不是整数
def test_merge_rejects_fractional_sequence_numbers(demo, tmp_path):
    data = tmp_path / "记录表"
    shutil.copytree(demo[0] / "记录表", data)

    def fn(ws, col):
        for r in range(3, ws.max_row):
            aid = ws.cell(row=r, column=col["回答编号"]).value
            if aid and ws.cell(row=r + 1, column=col["回答编号"]).value == aid:
                ws.cell(row=r + 1, column=col["序号"]).value = 1.5
                return aid
    aid = _edit(data / "队员甲_R1.xlsx", "引用记录", fn)
    res = P.merge(data, tmp_path / "out")
    items = next(v for k, v in res["issues"].items() if "不是正整数" in k)
    assert any(aid in x and "1.5" in x for x in items)
    c = P._read(tmp_path / "out" / "citations.csv")
    before = P._read(demo[1] / "citations.csv")
    assert c["引用编号"].is_unique
    assert (c["回答编号"] == aid).sum() == (before["回答编号"] == aid).sum()


# 评审·会算错 11：开始只填时刻、结束填了日期
def test_merge_mixed_time_formats(demo, tmp_path):
    data = tmp_path / "记录表"
    shutil.copytree(demo[0] / "记录表", data)

    def fn(ws, col):
        ws.cell(row=3, column=col["开始时间"]).value = "19:00"
        return ws.cell(row=3, column=col["回答编号"]).value
    aid = _edit(data / "队员甲_R1.xlsx", "回答记录", fn)
    res = P.merge(data, tmp_path / "out")
    assert not any("耗时" in k or "时间" in k for k in res["issues"])
    a = P._read(tmp_path / "out" / "answers.csv").set_index("回答编号")
    before = P._read(demo[1] / "answers.csv").set_index("回答编号")
    assert a.loc[aid, "耗时（分钟）"] == before.loc[aid, "耗时（分钟）"]     # 模拟数据的开始时间正是 19:00


# ---------- 空结果（评审·会报错 1） ----------

def test_pipeline_without_any_citation(demo, tmp_path):
    data = tmp_path / "记录表"
    shutil.copytree(demo[0] / "记录表", data)
    for path in data.glob("*.xlsx"):
        wb = load_workbook(path)
        wb["引用记录"].delete_rows(3, wb["引用记录"].max_row)
        ws = wb["回答记录"]
        col = {c.value: c.column for c in ws[1]}
        for r in range(3, ws.max_row + 1):
            if ws.cell(row=r, column=col["回答编号"]).value:
                ws.cell(row=r, column=col["引用数"]).value = 0
                ws.cell(row=r, column=col["是否显示引用"]).value = "否"
        wb.save(path)
    out = tmp_path / "out"
    assert P.merge(data, out)["citations"] == 0
    assert P.prepare(out)["pages"] == 0
    assert P.kappa(out)["n"] == 0
    assert P.finalize(out)["adoption_rows"] == 0
    text = P.report(out, b=50).read_text(encoding="utf-8")
    assert "## 5." in text and "nan" not in text


def test_no_disagreement(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    a = W.read_annotation_workbook(out / "标注_主标注.xlsx").set_index("页面编号")

    def fn(ws, col):                     # 副标注把双人标注的网页标得和主标注一模一样
        for r in range(2, ws.max_row + 1):
            pid = ws.cell(row=r, column=col["页面编号"]).value
            if pid in a.index:
                for k in P.LABELS + C.SIGNALS:
                    ws.cell(row=r, column=col[k]).value = a.loc[pid, k] or None
    _edit(out / "标注_副标注.xlsx", "页面", fn)
    res = P.kappa(out)
    assert res["disagreements"] == 0 and res["kappa_type"] == pytest.approx(1.0)
    assert len(W.read_adjudication_workbook(out / "裁决.xlsx")) == 0
    assert P.finalize(out)["adoption_rows"] > 0


def test_no_mismatch_at_all(demo, tmp_path):
    out = _copy_out(demo, tmp_path)
    labels = {"页面能否打开": "是", "域名级（人工修正）": None, "内容类型": "原创新闻", "内容级等级": "A"}

    def fn(ws, col):
        for r in range(2, ws.max_row + 1):
            for k, v in labels.items():
                ws.cell(row=r, column=col[k]).value = v
    for who in P.ROLES:
        _edit(out / f"标注_{who}.xlsx", "页面", fn)
    P.kappa(out)
    fin = P.finalize(out)
    assert fin["strict_pages"] == fin["broad_pages"] == fin["adoption_rows"] == 0
    assert len(W.read_adoption_workbook(out / "采纳判定.xlsx")) == 0
    text = P.report(out, b=50).read_text(encoding="utf-8")
    assert "退化（上界约" in text and "不需要判定" in text and "一个都没有" in text
    assert "3/n 法则取单侧 95% 上限" in text and "ρ 算不出" in text


def test_demo_refuses_real_data_dir(tmp_path):
    with pytest.raises(SystemExit):
        S.run_demo(C.DATA_DIR / "out")
    (tmp_path / "x.txt").write_text("别的东西", encoding="utf-8")
    with pytest.raises(SystemExit):
        S.run_demo(tmp_path)

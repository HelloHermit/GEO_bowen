"""Excel 读写：读队员的记录表；写和读标注工作簿、裁决表、采纳判定表。"""
import math
import unicodedata
from datetime import date, datetime, time

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import config as C

FONT = "Arial"
F_HEAD = Font(name=FONT, size=10, bold=True, color="FFFFFF")
F_NORM = Font(name=FONT, size=10)
FILL_HEAD = PatternFill("solid", fgColor="1F4E78")
FILL_IN = PatternFill("solid", fgColor="FFF2CC")       # 需要填写：浅黄
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


# ---------- 读队员的记录表 ----------

def _rows(ws):
    """读一个工作表：第 1 行是表头，返回字典列表。"""
    it = ws.iter_rows(values_only=True)
    header = [str(h).strip() if h is not None else "" for h in next(it)]
    out = []
    for r in it:
        if r is None or all(v is None or str(v).strip() == "" for v in r):
            continue
        out.append({h: v for h, v in zip(header, r) if h})
    return out


def _is_sample(row):
    """模板第 2 行的示例：带“示例行”字样，并且内容还是模板原样。被改成真实记录的那一行不算示例。"""
    if not any(isinstance(v, str) and C.SAMPLE_MARK in v for v in row.values()):
        return False
    if "回答全文" in row:
        return _text(row.get("回答全文")) in ("", C.SAMPLE_ANSWER)
    return _text(row.get("标题")).startswith(C.SAMPLE_TITLE)


def _text(v):
    """单元格的值转成去掉首尾空白的字符串；空单元格（None 或 NaN）为空字符串，整数形式的小数去掉“.0”。"""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def read_member_workbook(path):
    """返回 (回答表, 引用表, 执行顺序表, 问题清单) 四个 DataFrame。公式列不读，后面由脚本重算。"""
    wb = load_workbook(path, data_only=True, read_only=True)
    # 漏填回答编号的行也读进来，由 merge 报告
    answers = [r for r in _rows(wb["回答记录"])
               if (_text(r.get("回答编号")) or _text(r.get("回答全文"))) and not _is_sample(r)]
    cites = [r for r in _rows(wb["引用记录"])
             if (_text(r.get("回答编号")) or _text(r.get("链接"))) and not _is_sample(r)]
    plan = _rows(wb["执行顺序"])
    questions = _rows(wb["问题清单"])
    wb.close()
    a = pd.DataFrame(answers)
    c = pd.DataFrame(cites)
    keep_c = ["回答编号", "序号", "标题", "链接", "显示来源名", "备注"]
    c = c[[k for k in keep_c if k in c.columns]] if len(c) else pd.DataFrame(columns=keep_c)
    c = c.rename(columns={"备注": "采集备注"})      # 和标注时的“备注”区分开
    p = pd.DataFrame(plan)
    q = pd.DataFrame(questions)
    return a, c, p, q


# 开始、结束时间能读的写法和它带的信息：full 有年月日，md 只有月日，time 只有时刻
_TIME_FORMATS = [
    ("%Y-%m-%d %H:%M", "full"), ("%Y-%m-%d %H:%M:%S", "full"), ("%Y/%m/%d %H:%M", "full"),
    ("%Y/%m/%d %H:%M:%S", "full"), ("%Y年%m月%d日 %H:%M", "full"), ("%Y年%m月%d日%H:%M", "full"),
    ("%m-%d %H:%M", "md"), ("%m/%d %H:%M", "md"), ("%m月%d日 %H:%M", "md"), ("%m月%d日%H:%M", "md"),
    ("%H:%M", "time"), ("%H:%M:%S", "time"),
]
PLACEHOLDER_DAY = date(2000, 1, 1)   # 只填了时刻时先放在这一天，由 merge 按另一端补日期


def parse_time(v):
    """把开始、结束时间转成 (datetime, 精度)。精度是 "full"（有年月日）、"md"（只有月日，年份先按 2000 年）
    或 "time"（只有时刻，日期先按 2000-01-01）；读不出来返回 (None, None)。全角数字和冒号也认。"""
    if isinstance(v, datetime):
        return v, "full"
    if isinstance(v, date):
        return datetime.combine(v, time()), "full"
    if isinstance(v, time):
        return datetime.combine(PLACEHOLDER_DAY, v), "time"
    s = " ".join(unicodedata.normalize("NFKC", _text(v)).split())
    if not s:
        return None, None
    for fmt, level in _TIME_FORMATS:
        try:
            if level == "md":      # 先补一个闰年，2 月 29 日也能读
                return datetime.strptime("2000 " + s, "%Y " + fmt), level
            if level == "time":
                return datetime.combine(PLACEHOLDER_DAY, datetime.strptime(s, fmt).time()), level
            return datetime.strptime(s, fmt), level
        except ValueError:
            continue
    return None, None


# ---------- 通用写表 ----------

def _header(ws, cols, widths):
    for i, (name, w) in enumerate(zip(cols, widths), start=1):
        c = ws.cell(row=1, column=i, value=name)
        c.font, c.fill, c.border = F_HEAD, FILL_HEAD, BORDER
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[c.column_letter].width = w
    ws.freeze_panes = "B2"


def _options_sheet(wb, lists):
    """把下拉列表的选项放在“选项”工作表，返回 {名称: 引用公式}。"""
    ws = wb.create_sheet("选项")
    refs = {}
    for j, (name, vals) in enumerate(lists.items(), start=1):
        col = ws.cell(row=1, column=j).column_letter
        ws.cell(row=1, column=j, value=name).font = Font(name=FONT, size=10, bold=True)
        for i, v in enumerate(vals, start=2):
            ws.cell(row=i, column=j, value=v).font = F_NORM
        refs[name] = f"=选项!${col}$2:${col}${len(vals) + 1}"
    return refs


def _validate(ws, ref, col_letter, n_rows):
    """给 col_letter 列第 2 行起的 n_rows 行加下拉列表，手打不在列表里的值时 Excel 会拦下；没有数据行时不加。
    粘贴进来的值 Excel 不拦，脚本读的时候还会再查一遍。"""
    if n_rows <= 0:
        return
    d = DataValidation(type="list", formula1=ref, allow_blank=True, showErrorMessage=True,
                       errorTitle="不在选项里", error="请从下拉列表里选一项。")
    ws.add_data_validation(d)
    d.add(f"{col_letter}2:{col_letter}{n_rows + 1}")


def _note_sheet(wb, lines):
    ws = wb.create_sheet("说明", 0)
    ws.column_dimensions["A"].width = 100
    for i, line in enumerate(lines, start=1):
        c = ws.cell(row=i, column=1, value=line)
        c.font = Font(name=FONT, size=12 if i == 1 else 10, bold=(i == 1))
        c.alignment = Alignment(wrap_text=True, vertical="top")


# ---------- 标注工作簿 ----------

GRADE = "页面判定"     # 标注员给页面定的 A–D（手册第一版叫“内容级等级”）
ANNOT_AUTO = ["页面编号", "链接", "标题", "显示来源名", "主域名", "注册域名", "被引次数"]
ANNOT_INPUT = ["页面能否打开", "内容类型", GRADE, *C.SIGNALS, "标注人", "备注"]


def write_annotation_workbook(path, pages, role):
    """pages 需含 ANNOT_AUTO 各列。每行一个网页，黄色列由标注人填写；role 只用在说明页的标题里。

    不放网站代理评级（10/26 定，同步清单 C-5）：页面判定冻结后，脚本再合并代理评级、算错配。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "页面"
    cols = ANNOT_AUTO + ANNOT_INPUT
    widths = [9, 40, 36, 14, 22, 18, 7] + [8, 20, 9, 8, 8, 10, 10, 9, 24]
    _header(ws, cols, widths)
    n = len(pages)
    idx = {name: i for i, name in enumerate(cols, start=1)}
    letter = {name: ws.cell(row=1, column=i).column_letter for name, i in idx.items()}
    for r, (_, p) in enumerate(pages.iterrows(), start=2):
        for name in ANNOT_AUTO:
            v = p[name]
            cell = ws.cell(row=r, column=idx[name], value=None if pd.isna(v) else v)
            if name == "链接" and isinstance(v, str) and v:
                cell.hyperlink = v
                cell.font = Font(name=FONT, size=10, color="0563C1", underline="single")
            else:
                cell.font = F_NORM
            cell.border = BORDER
        for name in ANNOT_INPUT:
            cell = ws.cell(row=r, column=idx[name])
            cell.fill, cell.border, cell.font = FILL_IN, BORDER, F_NORM
    refs = _options_sheet(wb, {"是否": C.YES_NO, "内容类型": C.CONTENT_TYPES, GRADE: C.GRADES})
    _validate(ws, refs["是否"], letter["页面能否打开"], n)
    _validate(ws, refs["内容类型"], letter["内容类型"], n)
    _validate(ws, refs[GRADE], letter[GRADE], n)
    for name in C.SIGNALS:
        _validate(ws, refs["是否"], letter[name], n)
    _note_sheet(wb, [
        f"GEO 预实验标注工作簿（{role}）",
        "每行一个网页。同一个网页在不同回答里被引用，只在这里标一次。",
        "浅黄色的列由你填写，规则见《GEO 标注手册（第二版）》：页面能否打开、内容类型、页面判定（A–D）、四项付费信号。",
        "表里只放网站代理评级为 A、B 的网页，但不显示代理评级，也请不要去查这个网站的等级：只看这一页本身判断。",
        "“是否被采纳”不在这里填，定稿后会另发一张采纳判定表。",
        "请独立标注，不要和其他标注员商量，也不要参考 AI 的判断。拿不准的写进“备注”。",
        f"生成时间：{datetime.now():%Y-%m-%d %H:%M}",
    ])
    wb.save(path)


def read_annotation_workbook(path):
    """返回页面编号、链接和黄色各列，都是字符串。不去重：同一个页面编号出现几次，由 pipeline 检查。"""
    wb = load_workbook(path, data_only=True, read_only=True)
    rows = _rows(wb["页面"])
    wb.close()
    df = pd.DataFrame(rows)
    keep = ["页面编号", "链接"] + ANNOT_INPUT
    for k in keep:
        if k not in df.columns:
            df[k] = None
    df = df[keep].copy()
    for k in keep:
        df[k] = df[k].map(_text)
    return df[df["页面编号"] != ""].reset_index(drop=True)


# ---------- 代理评级补定表 ----------

SUPP_AUTO = ["补定编号", "类型", "主域名", "注册域名", "补定键", "显示来源名", "示例标题",
             "示例链接1", "示例链接2", "示例链接3", "被引次数"]
SUPP_INPUT = ["网站或账号的主体", "代理评级", "依据", "补定人", "备注"]
SUPP_COLS = SUPP_AUTO + SUPP_INPUT


def write_supplement_workbook(path, rows, role, batch):
    """对照表查不到等级的网站、自媒体平台上的账号、包装链接的网页，由不做页面判定的人只看主体补定代理评级。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "补定"
    _header(ws, SUPP_COLS, [10, 8, 22, 18, 30, 16, 30, 36, 24, 24, 7, 24, 9, 30, 9, 20])
    n = len(rows)
    for r, (_, row) in enumerate(rows.iterrows(), start=2):
        for j, name in enumerate(SUPP_COLS, start=1):
            v = row.get(name, "")
            cell = ws.cell(row=r, column=j, value=None if pd.isna(v) or v == "" else v)
            cell.font, cell.border = F_NORM, BORDER
            if name in SUPP_INPUT:
                cell.fill = FILL_IN
            if name.startswith("示例链接") and isinstance(v, str) and v:
                cell.hyperlink = v
                cell.font = Font(name=FONT, size=10, color="0563C1", underline="single")
    refs = _options_sheet(wb, {"代理评级": C.SUPP_OPTIONS})
    _validate(ws, refs["代理评级"], get_column_letter(SUPP_COLS.index("代理评级") + 1), n)
    _note_sheet(wb, [
        f"网站代理评级补定表（第 {batch} 批，{role}）",
        "这些网站在域名对照表里查不到等级。请只看网站或账号的主体（谁在运营），按《GEO 标注手册（第二版）》第一步定 A–D，"
        "不看具体某一页写了什么，也不要问 AI。",
        "“类型”为“网站”的，一行一个网站，示例链接只用来帮你认出网站，按手册第一步的表定 A–D。"
        "为“账号”的是公众号、百家号、头条号、网易号、搜狐号、微博、抖音、小红书、B 站这类平台上的文章"
        "（公众号、搜狐号、微博同一账号合成一行，其余一篇一行）：打开链接看是哪个账号发的，"
        "政府或稿源单位的官方账号定 A，确认不了主体的定 D，其余定 C。"
        "为“网页”的是原站参数有问题的搜索引擎包装链接，打开看是哪个网站，按它的主体定。"
        "链接打不开、看不出是谁发的，选“无法判断”。",
        f"判断不了主体的，代理评级选“{C.UNSURE}”，这些网页不做页面判定。依据写一句即可，例如“稿源单位名单·中央新闻网站”。",
        "补完把文件原样交回项目负责人。不要增删行，不要改白底各列（“补定键”是脚本认行用的）。",
    ])
    wb.save(path)


def read_supplement_workbook(path):
    wb = load_workbook(path, data_only=True, read_only=True)
    df = pd.DataFrame(_rows(wb["补定"]))
    wb.close()
    for k in SUPP_COLS:
        if k not in df.columns:
            df[k] = ""
        df[k] = df[k].map(_text)
    return df[df["补定编号"] != ""].reset_index(drop=True)


# ---------- 裁决表 ----------

ADJ_LABELS = ["页面能否打开", "内容类型", GRADE]   # 双人标注要比对的三项
ADJ_COLS = (["页面编号", "链接", "标题", "主域名"]
            + [f"{who}·{f}" for who in ("主标注", "副标注", "裁决") for f in ADJ_LABELS]
            + ["裁决理由", "裁决人"])


def write_adjudication_workbook(path, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = "裁决"
    _header(ws, ADJ_COLS, [9, 40, 36, 20] + [8, 18, 9] * 3 + [30, 9])
    n = len(rows)
    for r, (_, row) in enumerate(rows.iterrows(), start=2):
        for j, name in enumerate(ADJ_COLS, start=1):
            v = row.get(name, "")
            cell = ws.cell(row=r, column=j, value=None if pd.isna(v) or v == "" else v)
            cell.font, cell.border = F_NORM, BORDER
            if name.startswith("裁决"):
                cell.fill = FILL_IN
            if name == "链接" and isinstance(v, str) and v:
                cell.hyperlink = v
    refs = _options_sheet(wb, {"是否": C.YES_NO, "内容类型": C.CONTENT_TYPES, GRADE: C.GRADES})
    letter = {name: get_column_letter(i) for i, name in enumerate(ADJ_COLS, start=1)}
    _validate(ws, refs["是否"], letter["裁决·页面能否打开"], n)
    _validate(ws, refs["内容类型"], letter["裁决·内容类型"], n)
    _validate(ws, refs[GRADE], letter[f"裁决·{GRADE}"], n)
    _note_sheet(wb, [
        "双人标注分歧裁决表",
        f"这里只列两位标注员意见不一致的网页：页面能否打开、内容类型、{GRADE}三项中至少一项不同。",
        "两人一致的项已经预填，可以改。按《GEO 标注手册（第二版）》裁决，填写裁决结果和一句理由；规则需要修订的，在理由里写明。",
        "表里不显示网站代理评级，裁决时也只看页面本身，不参考 AI 的判断。",
        f"页面能否打开裁决为“否”的，内容类型选“{C.OTHER_TYPE}”，{GRADE}空着；"
        f"能打开、内容类型是“{C.OTHER_TYPE}”的，{GRADE}也可以空着。",
        "三项要互相一致，finalize 会检查；只按单元格里的选项算，手打的近似写法会被退回。",
    ])
    wb.save(path)


def read_adjudication_workbook(path):
    wb = load_workbook(path, data_only=True, read_only=True)
    df = pd.DataFrame(_rows(wb["裁决"]))
    wb.close()
    for k in ADJ_COLS:
        if k not in df.columns:
            df[k] = ""
        df[k] = df[k].map(_text)
    return df


# ---------- 采纳判定表 ----------

ADOPT_FILL = [*C.ADOPT_ITEMS, "判定人", "备注"]
ADOPT_COLS = ["判定编号", "回答编号", "平台", "题号", "问题", "页面编号", "页面标题", "链接", "错配口径", "引用序号",
              "回答全文", *ADOPT_FILL]


def write_adoption_workbook(path, rows):
    """一行一个“回答 × 错配网页”（10/26 定，同步清单 C-3），三项各判是、否、无法判断或不适用。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "采纳判定"
    _header(ws, ADOPT_COLS, [34, 30, 9, 8, 30, 9, 30, 36, 10, 9, 70, 10, 10, 10, 9, 24])
    n = len(rows)
    for r, (_, row) in enumerate(rows.iterrows(), start=2):
        for j, name in enumerate(ADOPT_COLS, start=1):
            v = row.get(name, "")
            cell = ws.cell(row=r, column=j, value=None if pd.isna(v) or v == "" else v)
            cell.font, cell.border = F_NORM, BORDER
            cell.alignment = Alignment(wrap_text=name in ("回答全文", "问题", "页面标题"), vertical="top")
            if name in ADOPT_FILL:
                cell.fill = FILL_IN
            if name == "链接" and isinstance(v, str) and v:
                cell.hyperlink = v
    refs = _options_sheet(wb, {"判定": C.ADOPT_OPTIONS})
    for item in C.ADOPT_ITEMS:
        _validate(ws, refs["判定"], get_column_letter(ADOPT_COLS.index(item) + 1), n)
    _note_sheet(wb, [
        "错配页面的采纳判定表",
        "一行是一个回答里的一个错配网页（同一回答多次引用同一网页，只判一次；“引用序号”是它在参考资料里的序号）。",
        "三项各判一次：品牌提及——回答里出现了这一页推荐的品牌或机构；主张复述——回答里重复了这一页的具体说法（数字、排名、独特说法）；"
        "引用支持——回答正文里有句子挂着指向这一页的角标，而不只是出现在参考资料列表里。",
        "这一页没有推广任何品牌，“品牌提及”选“不适用”；平台不显示角标，“引用支持”选“不适用”。拿不准选“无法判断”。",
        "判定方法见《GEO 标注手册（第二版）》第四步。不参考 AI 的判断。引用不等于采纳。",
    ])
    wb.save(path)


def read_adoption_workbook(path):
    wb = load_workbook(path, data_only=True, read_only=True)
    df = pd.DataFrame(_rows(wb["采纳判定"]))
    wb.close()
    for k in ADOPT_COLS:
        if k not in df.columns:
            df[k] = ""
        df[k] = df[k].map(_text)
    return df

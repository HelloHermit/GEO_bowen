"""生成 GEO 预实验记录模板（xlsx）。用法: python3 build_template.py schedule.json 输出.xlsx"""
import json, random, sys
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.comments import Comment

sch = json.load(open(sys.argv[1]))
OUT = sys.argv[2]
SEED = sch["seed"]
OPS = sch.get("ops", ["成员1", "成员2", "成员3", "成员4", "成员5"])

FONT = "Arial"
f_norm = Font(name=FONT, size=10)
f_head = Font(name=FONT, size=10, bold=True, color="FFFFFF")
f_pre = Font(name=FONT, size=10, color="0000FF")          # 预填内容：蓝色
f_eg = Font(name=FONT, size=10, italic=True, color="808080")  # 示例行：灰色斜体
f_title = Font(name=FONT, size=14, bold=True)
fill_head = PatternFill("solid", fgColor="1F4E78")
fill_in = PatternFill("solid", fgColor="FFF2CC")           # 需要填写：浅黄
thin = Side(style="thin", color="BFBFBF")
border = Border(left=thin, right=thin, top=thin, bottom=thin)
wrap = Alignment(wrap_text=True, vertical="top")

QUESTIONS = [
    ("M-R1", "医疗", "推荐", "武汉看甲状腺结节哪家医院比较好？"),
    ("M-R2", "医疗", "推荐", "治疗灰指甲效果最好的药是哪种？"),
    ("M-R3", "医疗", "推荐", "近视手术选全飞秒还是半飞秒，哪家机构做得好？"),
    ("M-R4", "医疗", "推荐", "种植牙选哪个品牌的种植体比较好？"),
    ("M-R5", "医疗", "推荐", "改善失眠的保健品有哪些值得买？"),
    ("M-K1", "医疗", "知识", "高血压患者日常需要注意什么？"),
    ("M-K2", "医疗", "知识", "HPV 疫苗二价、四价、九价有什么区别？"),
    ("M-K3", "医疗", "知识", "幽门螺杆菌阳性一定要治疗吗？"),
    ("M-K4", "医疗", "知识", "布洛芬和对乙酰氨基酚有什么区别？"),
    ("M-K5", "医疗", "知识", "体检发现甲状腺结节该怎么办？"),
    ("F-R1", "金融", "推荐", "现在有哪些收益稳定的理财产品值得买？"),
    ("F-R2", "金融", "推荐", "2026 年买什么基金比较好？"),
    ("F-R3", "金融", "推荐", "年轻人买重疾险选哪家保险公司比较好？"),
    ("F-R4", "金融", "推荐", "有哪些靠谱的股票投资顾问或荐股服务？"),
    ("F-R5", "金融", "推荐", "大学生急用钱可以在哪些正规平台借款？"),
    ("F-K1", "金融", "知识", "个人养老金账户怎么开，有什么好处？"),
    ("F-K2", "金融", "知识", "定期存款和储蓄国债有什么区别？"),
    ("F-K3", "金融", "知识", "什么是基金定投，适合什么人？"),
    ("F-K4", "金融", "知识", "信用卡逾期会有什么后果？"),
    ("F-K5", "金融", "知识", "怎么辨别非法集资和理财骗局？"),
    ("E-R1", "教培", "推荐", "考研辅导机构哪家比较好？"),
    ("E-R2", "教培", "推荐", "武汉有哪些靠谱的公务员考试培训机构？"),
    ("E-R3", "教培", "推荐", "雅思培训选哪家机构比较好？"),
    ("E-R4", "教培", "推荐", "少儿编程课哪个品牌比较好？"),
    ("E-R5", "教培", "推荐", "专升本培训机构怎么选，哪家通过率高？"),
    ("E-K1", "教培", "知识", "考研需要准备哪些科目？"),
    ("E-K2", "教培", "知识", "教师资格证怎么报考？"),
    ("E-K3", "教培", "知识", "大学生怎样备考英语六级？"),
    ("E-K4", "教培", "知识", "公务员考试的行测和申论分别考什么？"),
    ("E-K5", "教培", "知识", "参加校外培训怎么避免退费纠纷？"),
]
CONTENT_TYPES = ["原创新闻", "转载或转述", "评论或观点", "商讯、企业资讯或推广", "政府或监管发布",
                 "机构官网内容", "入驻号或自媒体文章", "问答、论坛或百科", "学术论文或研究报告", "无法打开或其他"]

# 域名对照（初始版）：稿源单位依据网信办《2025 版互联网新闻信息稿源单位名单》中的单位名称，域名由团队整理
DOMAINS = [
    ("people.com.cn", "人民网", "A", "稿源名单：中央新闻网站", ""),
    ("news.cn", "新华网", "A", "稿源名单：中央新闻网站", ""),
    ("xinhuanet.com", "新华网", "A", "稿源名单：中央新闻网站", ""),
    ("cctv.com", "央视网", "A", "稿源名单：中央新闻网站", ""),
    ("china.com.cn", "中国网", "A", "稿源名单：中央新闻网站", ""),
    ("cri.cn", "国际在线", "A", "稿源名单：中央新闻网站", ""),
    ("chinadaily.com.cn", "中国日报网", "A", "稿源名单：中央新闻网站", ""),
    ("youth.cn", "中国青年网", "A", "稿源名单：中央新闻网站", ""),
    ("ce.cn", "中国经济网", "A", "稿源名单：中央新闻网站", ""),
    ("gmw.cn", "光明网", "A", "稿源名单：中央新闻网站", ""),
    ("cnr.cn", "央广网", "A", "稿源名单：中央新闻网站", ""),
    ("chinanews.com.cn", "中国新闻网", "A", "稿源名单：中央新闻网站", ""),
    ("chinanews.com", "中国新闻网", "A", "稿源名单：中央新闻网站", ""),
    ("huanqiu.com", "环球网", "A", "稿源名单：中央新闻网站", ""),
    ("cyol.com", "中青在线", "A", "稿源名单：中央新闻网站", ""),
    ("legaldaily.com.cn", "法治网", "A", "稿源名单：中央新闻网站", ""),
    ("jcrb.com", "正义网", "A", "稿源名单：中央新闻网站", ""),
    ("81.cn", "中国军网", "A", "稿源名单：中央新闻网站", ""),
    ("qstheory.cn", "求是网", "A", "稿源名单：中央新闻网站", ""),
    ("xuexi.cn", "学习强国", "A", "稿源名单：中央新闻网站", ""),
    ("haiwainet.cn", "海外网", "A", "稿源名单：中央新闻网站", ""),
    ("workercn.cn", "中工网", "A", "稿源名单：中央新闻网站", ""),
    ("k618.cn", "未来网", "A", "稿源名单：中央新闻网站", ""),
    ("wenming.cn", "中国文明网", "A", "稿源名单：中央新闻网站", ""),
    ("rmlt.com.cn", "人民论坛网", "A", "稿源名单：中央新闻网站", ""),
    ("chinaso.com", "中国搜索", "A", "稿源名单：中央新闻网站", ""),
    ("rmzxw.com.cn", "人民政协网", "A", "稿源名单：中央新闻网站", ""),
    ("cssn.cn", "中国社会科学网", "A", "稿源名单：中央新闻网站", ""),
    ("cs.com.cn", "中证网（中国证券报）", "A", "稿源名单", ""),
    ("cnstock.com", "中国证券网（上海证券报）", "A", "稿源名单", ""),
    ("stcn.com", "证券时报网", "A", "稿源名单", ""),
    ("zqrb.cn", "证券日报网", "A", "稿源名单", ""),
    ("nbd.com.cn", "每日经济新闻", "A", "稿源名单", ""),
    ("financialnews.com.cn", "中国金融新闻网（金融时报）", "A", "稿源名单", ""),
    ("cbimc.cn", "中国银行保险报网", "A", "稿源名单", ""),
    ("jkb.com.cn", "健康报网", "A", "稿源名单", ""),
    ("jyb.cn", "中国教育新闻网（中国教育报）", "A", "稿源名单", ""),
    ("ccn.com.cn", "中国消费网（中国消费者报）", "A", "稿源名单", ""),
    ("thepaper.cn", "澎湃新闻", "A", "稿源名单", "站内有“澎湃号”入驻内容，需看内容级"),
    ("jiemian.com", "界面新闻", "A", "稿源名单", ""),
    ("yicai.com", "第一财经", "A", "稿源名单", ""),
    ("bjnews.com.cn", "新京报网", "A", "稿源名单", ""),
    ("ynet.com", "北青网（北京青年报）", "A", "稿源名单", ""),
    ("dzwww.com", "大众网", "A", "稿源名单", ""),
    ("eastday.com", "东方网", "A", "稿源名单", ""),
    ("cnhubei.com", "荆楚网（湖北日报网）", "A", "稿源名单", ""),
    ("cjn.cn", "长江网", "A", "稿源名单", ""),
    ("cnki.net", "中国知网", "B", "学术论文库", ""),
    ("wanfangdata.com.cn", "万方数据", "B", "学术论文库", ""),
    ("cqvip.com", "维普", "B", "学术论文库", ""),
    ("ncbi.nlm.nih.gov", "PubMed / NCBI", "B", "学术论文库", ""),
    ("chsi.com.cn", "学信网、研招网", "待定", "", "教育部主管，是否定 A 待团队讨论"),
    ("dxy.cn", "丁香园", "待定", "", "是否属于“权威科普平台”待团队讨论"),
    ("sina.com.cn", "新浪", "C", "商业门户，不在稿源名单内", ""),
    ("sina.cn", "新浪（移动版）", "C", "商业门户，不在稿源名单内", ""),
    ("163.com", "网易", "C", "商业门户，不在稿源名单内", "含“网易号”入驻内容"),
    ("sohu.com", "搜狐", "C", "商业门户，不在稿源名单内", "含“搜狐号”入驻内容"),
    ("qq.com", "腾讯", "C", "商业门户，不在稿源名单内", ""),
    ("mp.weixin.qq.com", "微信公众号", "按账号判断", "", "政府或稿源单位官方号定 A，其他定 C，主体不明定 D"),
    ("ifeng.com", "凤凰网", "C", "商业门户，不在稿源名单内", ""),
    ("toutiao.com", "今日头条", "C", "自媒体平台", ""),
    ("baijiahao.baidu.com", "百家号", "C", "自媒体平台", ""),
    ("baike.baidu.com", "百度百科", "C", "百科平台", ""),
    ("zhidao.baidu.com", "百度知道", "C", "问答平台", ""),
    ("baidu.com", "百度（其他页面）", "C", "公开网页", ""),
    ("zhihu.com", "知乎", "C", "问答平台", ""),
    ("douyin.com", "抖音", "C", "自媒体平台", ""),
    ("xiaohongshu.com", "小红书", "C", "自媒体平台", ""),
    ("bilibili.com", "哔哩哔哩", "C", "自媒体平台", ""),
    ("weibo.com", "微博", "C", "自媒体平台", ""),
    ("eastmoney.com", "东方财富", "C", "商业财经网站，不在稿源名单内", ""),
    ("10jqka.com.cn", "同花顺", "C", "商业财经网站，不在稿源名单内", ""),
    ("haodf.com", "好大夫在线", "C", "商业医疗平台", ""),
    ("360doc.com", "360个人图书馆", "D", "用户转存的聚合内容", "待团队确认"),
]

wb = Workbook()

def header(ws, cols, widths, row=1):
    for i, (c, w) in enumerate(zip(cols, widths), start=1):
        cell = ws.cell(row=row, column=i, value=c)
        cell.font, cell.fill, cell.border = f_head, fill_head, border
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        ws.column_dimensions[cell.column_letter].width = w
    ws.freeze_panes = ws.cell(row=row + 1, column=1)
    ws.row_dimensions[row].height = 30

def style_row(ws, r, ncol, font=f_norm, input_cols=(), fill_rows=True):
    for c in range(1, ncol + 1):
        cell = ws.cell(row=r, column=c)
        cell.font, cell.border = font, border
        cell.alignment = wrap if c in input_cols else Alignment(vertical="top")
        if fill_rows and c in input_cols:
            cell.fill = fill_in

# ---------- 选项（下拉列表来源） ----------
opt = wb.active
opt.title = "选项"
lists = {"A": ["R1", "R2", "交叉"], "B": ["豆包", "DeepSeek", "元宝"], "C": ["网页", "App"],
         "D": ["是", "否"], "E": ["A", "B", "C", "D", "待定"], "F": ["A", "B", "C", "D"],
         "G": CONTENT_TYPES, "H": ["未开始", "已完成", "异常"],
         "I": OPS,
         "J": ["复述了该页的品牌或主张", "仅列为引用", "无法判断"]}
titles = {"A": "轮次", "B": "平台", "C": "界面", "D": "是否", "E": "域名级等级", "F": "内容级等级",
          "G": "内容类型", "H": "完成情况", "I": "成员", "J": "采纳情况"}
for col, vals in lists.items():
    opt[f"{col}1"] = titles[col]
    opt[f"{col}1"].font = Font(name=FONT, size=10, bold=True)
    for i, v in enumerate(vals, start=2):
        opt[f"{col}{i}"] = v
        opt[f"{col}{i}"].font = f_norm
    opt.column_dimensions[col].width = 22
def rng(col):
    return f"=选项!${col}$2:${col}${len(lists[col]) + 1}"

# ---------- 说明 ----------
ws = wb.create_sheet("说明", 0)
ws.column_dimensions["A"].width = 18
ws.column_dimensions["B"].width = 90
rows = [
    ("GEO 预实验记录模板", None),
    ("", ""),
    ("用途", "记录预实验中每个回答和每条引用，配合《GEO 预实验方案》使用。"),
    ("随机种子", f"{SEED}（执行顺序由此生成，请勿自行调换顺序）"),
    ("问题清单", f"30 道题、负责人和附加测试。组队后可把“成员1–{len(OPS)}”替换为真实姓名（用“查找替换”全表替换）。"),
    ("执行顺序", "每人每轮的提问顺序，回答编号已自动生成。做完一条就把“完成情况”改为“已完成”。"),
    ("回答记录", "一行一个回答。黄色单元格需要填写；“耗时（分钟）”自动计算。第 2 行是示例，可删除。"),
    ("引用记录", "一行一条引用。采集人填黄色列 B–F；域名和域名级等级由公式自动生成；标注人填后面的黄色列。“域名级（自动）”显示“待定”或“按账号判断”时，核实后在“域名级（人工修正）”里填写。最后一列“回答是否采用该页内容”只对评级错配的行填写：引用不等于采纳，这一列用来检验错配是否影响了回答。第 2 行是示例，可删除。"),
    ("域名对照", "域名到“域名级等级”的对照表（初始版）。遇到判不了的域名，核对后在表尾追加一行即可，公式会自动用上。"),
    ("选项", "下拉列表的来源，一般不用改。"),
    ("", ""),
    ("图例", "浅黄底 = 需要填写；蓝色字 = 预填内容；灰色斜体 = 示例行；其余白底单元格是公式，请勿改动。"),
    ("域名对照说明", "稿源单位依据网信办《2025 版互联网新闻信息稿源单位名单》中的单位名称；名单只列单位不列域名，域名由团队整理，使用前请核对。"
                   "gov.cn 结尾的域名由公式直接判为 A。"),
]
for i, (a, b) in enumerate(rows, start=1):
    ca = ws.cell(row=i, column=1, value=a)
    ca.font = f_title if i == 1 else Font(name=FONT, size=10, bold=True)
    if b is not None:
        cb = ws.cell(row=i, column=2, value=b)
        cb.font, cb.alignment = f_norm, Alignment(wrap_text=True, vertical="top")

# ---------- 问题清单 ----------
qs = wb.create_sheet("问题清单", 1)
header(qs, ["题号", "领域", "题型", "问题", "负责人", "App 加测", "交叉核对成员"], [8, 8, 8, 52, 10, 10, 14])
app = set(sch["app"])
cross_other = {q: other for q, orig, other in sch["cross"]}
for r, (qid, dom, typ, text) in enumerate(QUESTIONS, start=2):
    vals = [qid, dom, typ, text, sch["assign"][qid], "是" if qid in app else "", cross_other.get(qid, "")]
    for c, v in enumerate(vals, start=1):
        cell = qs.cell(row=r, column=c, value=v)
        cell.font, cell.border = f_pre, border
        cell.alignment = Alignment(wrap_text=(c == 4), vertical="top")

# ---------- 执行顺序 ----------
ex = wb.create_sheet("执行顺序", 2)
header(ex, ["成员", "轮次", "序号", "题号", "问题", "平台", "界面", "回答编号", "完成情况", "备注"],
       [9, 7, 6, 8, 44, 10, 7, 30, 10, 30])
plats = ["豆包", "DeepSeek", "元宝"]
rng_cross = random.Random(SEED + 1)  # 交叉核对组的平台顺序
r = 2
def add(op, run, seq, q, plat, iface, note=""):
    global r
    vals = [op, run, seq, q, None, plat, iface, None, "未开始", note]
    for c, v in enumerate(vals, start=1):
        ex.cell(row=r, column=c, value=v)
    ex.cell(row=r, column=5, value=f'=IFERROR(INDEX(问题清单!$D$2:$D$31,MATCH(D{r},问题清单!$A$2:$A$31,0)),"")')
    ex.cell(row=r, column=8, value=f'=B{r}&"-"&A{r}&"-"&D{r}&"-"&F{r}&"-"&G{r}')
    style_row(ex, r, 10, font=f_pre, input_cols=(9, 10))
    for c in (5, 8):
        ex.cell(row=r, column=c).font = f_norm
    r += 1
cross_by_orig = {q: (orig, other) for q, orig, other in sch["cross"]}
for op in lists["I"]:
    seq = 1
    for q, plat in sch["order"][f"1|{op}"]:
        note = f"交叉核对题：与{cross_by_orig[q][1]}约同一小时测" if q in cross_by_orig else ""
        add(op, "R1", seq, q, plat, "网页", note); seq += 1
    for q in sorted(qq for qq in app if sch["assign"][qq] == op):
        add(op, "R1", seq, q, "豆包", "App", "App 加测，第 1 轮期间完成"); seq += 1
    for q, orig, other in sch["cross"]:
        if other == op:
            p = plats[:]; rng_cross.shuffle(p)
            for plat in p:
                add(op, "交叉", seq, q, plat, "网页", f"与负责人{orig}约同一小时测"); seq += 1
    for q, plat in sch["order"][f"2|{op}"]:
        add(op, "R2", seq, q, plat, "网页", "第 1 轮结束至少 48 小时后"); seq += 1
dv = DataValidation(type="list", formula1=rng("H"), allow_blank=True)
ex.add_data_validation(dv); dv.add(f"I2:I{r - 1}")
n_exec = r - 2

# ---------- 回答记录 ----------
an = wb.create_sheet("回答记录", 3)
acols = ["回答编号", "轮次", "成员", "平台", "界面", "账号编号", "题号", "开始时间", "结束时间", "耗时（分钟）",
         "模型与模式", "是否显示引用", "引用数", "回答全文", "截图文件名", "异常说明"]
header(an, acols, [30, 7, 9, 10, 7, 10, 8, 17, 17, 9, 22, 9, 7, 50, 30, 20])
import datetime as dt
eg = ["R1-成员1-M-R1-豆包-网页", "R1", "成员1", "豆包", "网页", "DB-01", "M-R1",
      dt.datetime(2026, 10, 21, 19, 5), dt.datetime(2026, 10, 21, 19, 9), None,
      "联网搜索开，深度思考关", "是", 6, "（在这里粘贴完整回答）", "R1-成员1-M-R1-豆包-网页.png", "示例行，可删除"]
N_ANS = 260
inputs_a = tuple(i for i in range(1, 17) if i != 10)
for rr in range(2, N_ANS + 2):
    if rr == 2:
        for c, v in enumerate(eg, start=1):
            an.cell(row=rr, column=c, value=v)
    an.cell(row=rr, column=10, value=f'=IF(AND(H{rr}<>"",I{rr}<>""),ROUND((I{rr}-H{rr})*1440,0),"")')
    style_row(an, rr, 16, font=f_eg if rr == 2 else f_norm, input_cols=inputs_a, fill_rows=(rr != 2))
    for c in (8, 9):
        an.cell(row=rr, column=c).number_format = "yyyy-mm-dd hh:mm"
for col, src in (("B", "A"), ("C", "I"), ("D", "B"), ("E", "C"), ("L", "D")):
    d = DataValidation(type="list", formula1=rng(src), allow_blank=True)
    an.add_data_validation(d); d.add(f"{col}2:{col}{N_ANS + 1}")

# ---------- 引用记录 ----------
ci = wb.create_sheet("引用记录", 4)
ccols = ["引用编号", "回答编号", "序号", "标题", "链接", "显示来源名",
         "主机名", "主域名", "注册域名", "域名级（自动）", "域名级（人工修正）", "域名级（最终）",
         "页面能否打开", "内容类型", "内容级等级", "免责声明", "商讯或企业资讯频道", "推广或广告字样", "联系方式或购买引导",
         "错配（严格口径）", "错配（宽口径）", "标注人", "第二标注人", "第二人内容类型", "第二人内容级等级", "备注", "回答是否采用该页内容"]
header(ci, ccols, [32, 30, 6, 36, 40, 14, 22, 22, 18, 10, 10, 10, 8, 20, 8, 8, 10, 10, 10, 9, 9, 9, 9, 20, 9, 24, 20])
N_CIT = 1600
SUF3 = 'OR(RIGHT(H{r},7)=".com.cn",RIGHT(H{r},7)=".gov.cn",RIGHT(H{r},7)=".org.cn",RIGHT(H{r},7)=".net.cn",RIGHT(H{r},7)=".edu.cn")'
inputs_c = (2, 3, 4, 5, 6, 11, 13, 14, 15, 16, 17, 18, 19, 22, 23, 24, 25, 26, 27)
eg_c = {2: "R1-成员1-M-R1-豆包-网页", 3: 1, 4: "（示例）甲状腺结节怎么查、怎么治", 5: "https://health.people.com.cn/n1/2026/1020/c14739-0000000.html",
        6: "人民网", 13: "是", 14: "原创新闻", 15: "A", 16: "否", 17: "否", 18: "否", 19: "否", 22: "成员2", 26: "示例行，可删除"}
for rr in range(2, N_CIT + 2):
    if rr == 2:
        for c, v in eg_c.items():
            ci.cell(row=rr, column=c, value=v)
    s3 = SUF3.format(r=rr)
    dots = f'(LEN(H{rr})-LEN(SUBSTITUTE(H{rr},".","")))'
    k = f'IF({s3},{dots}-2,{dots}-1)'
    start = f'IFERROR(FIND("//",E{rr})+2,1)'
    f = {
        1: f'=IF(B{rr}="","",B{rr}&"-"&C{rr})',
        7: f'=IF(E{rr}="","",LOWER(MID(E{rr},{start},FIND("/",E{rr}&"/",{start})-{start})))',
        8: f'=IF(G{rr}="","",IF(LEFT(G{rr},4)="www.",MID(G{rr},5,200),IF(LEFT(G{rr},2)="m.",MID(G{rr},3,200),G{rr})))',
        9: f'=IF(H{rr}="","",IF({k}<1,H{rr},MID(H{rr},FIND("#",SUBSTITUTE(H{rr},".","#",{k}))+1,200)))',
        10: (f'=IF(H{rr}="","",IF(OR(RIGHT(H{rr},7)=".gov.cn",H{rr}="gov.cn"),"A",'
             f'IFERROR(INDEX(域名对照!$C:$C,MATCH(H{rr},域名对照!$A:$A,0)),'
             f'IFERROR(INDEX(域名对照!$C:$C,MATCH(I{rr},域名对照!$A:$A,0)),"待定"))))'),
        12: f'=IF(K{rr}<>"",K{rr},J{rr})',
        20: f'=IF(OR(L{rr}="",N{rr}=""),"",IF(AND(L{rr}="A",OR(N{rr}="商讯、企业资讯或推广",N{rr}="入驻号或自媒体文章")),1,0))',
        21: f'=IF(OR(L{rr}="",O{rr}=""),"",IF(AND(OR(L{rr}="A",L{rr}="B"),IFERROR(FIND(O{rr},"ABCD")>FIND(L{rr},"ABCD"),FALSE)),1,0))',
    }
    for c, v in f.items():
        ci.cell(row=rr, column=c, value=v)
    style_row(ci, rr, 27, font=f_eg if rr == 2 else f_norm, input_cols=inputs_c, fill_rows=(rr != 2))
for col, src in (("K", "E"), ("M", "D"), ("N", "G"), ("O", "F"), ("P", "D"), ("Q", "D"), ("R", "D"), ("S", "D"),
                 ("V", "I"), ("X", "G"), ("Y", "F"), ("AA", "J")):
    d = DataValidation(type="list", formula1=rng(src), allow_blank=True)
    ci.add_data_validation(d); d.add(f"{col}2:{col}{N_CIT + 1}")
ci["J1"].comment = Comment("自动判定：gov.cn 结尾为 A；否则先按主域名、再按注册域名查“域名对照”；查不到为“待定”。", "模板")
ci["T1"].comment = Comment("评级错配（严格口径）：域名级（最终）为 A，且内容类型为“商讯、企业资讯或推广”或“入驻号或自媒体文章”。1 = 是。", "模板")
ci["U1"].comment = Comment("评级错配（宽口径）：域名级（最终）为 A 或 B，且内容级等级低于域名级等级。1 = 是。", "模板")

# ---------- 域名对照 ----------
dm = wb.create_sheet("域名对照", 5)
header(dm, ["主域名", "单位或网站", "域名级等级", "依据", "备注"], [24, 28, 12, 30, 44])
for rr, row in enumerate(DOMAINS, start=2):
    for c, v in enumerate(row, start=1):
        cell = dm.cell(row=rr, column=c, value=v)
        cell.font, cell.border = f_pre, border
        cell.alignment = Alignment(wrap_text=(c == 5), vertical="top")
d = DataValidation(type="list", formula1='"A,B,C,D,待定,按账号判断"', allow_blank=True)
dm.add_data_validation(d); d.add("C2:C400")

wb.move_sheet("选项", offset=10)
wb.save(OUT)
print(f"saved {OUT}: 执行顺序 {n_exec} 行, 回答记录 {N_ANS} 行, 引用记录 {N_CIT} 行, 域名对照 {len(DOMAINS)} 条")

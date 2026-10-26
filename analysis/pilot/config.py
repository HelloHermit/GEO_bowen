"""预实验分析的常量、默认路径和决策规则的阈值。"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DATA_DIR = REPO / "data" / "pilot"          # 队员填好的记录表放这里
OUT_DIR = DATA_DIR / "out"                  # 所有输出文件
DOMAIN_MAP = REPO / "pilot" / "domain_map.csv"
TEMPLATE = REPO / "pilot" / "GEO预实验记录模板.xlsx"

SEED = 20261026          # 抽样、分配和 bootstrap 的随机种子
DOUBLE_SHARE = 0.20      # 双人标注的抽样比例
BOOTSTRAP_B = 2000       # bootstrap 重抽样次数

PLATFORMS = ["豆包", "DeepSeek", "元宝", "千问"]
FIELDS = {"M": "医疗", "F": "金融", "E": "教培"}
QTYPES = {"R": "推荐", "K": "知识"}
CONTENT_TYPES = ["原创新闻", "转载或转述", "评论或观点", "商讯、企业资讯或推广", "政府或监管发布",
                 "机构官网内容", "入驻号或自媒体文章", "问答、论坛或百科", "学术论文或研究报告", "无法打开或其他"]
SIGNALS = ["免责声明", "商讯或企业资讯频道", "推广或广告字样", "联系方式或购买引导"]   # 付费信号，只记录、不参与错配判定
GRADES = ["A", "B", "C", "D"]
HIGH = ("A", "B")         # 只有代理评级为 A、B 的网页做页面判定（10/26 定，同步清单 C-10）
UNSURE = "无法判断"
SUPP_OPTIONS = GRADES + [UNSURE]                   # 补定表“代理评级”一栏的选项
SUPP_ROLES = ("建模", "写作与文献")                 # 补定代理评级的两个人，不做页面判定（C-5）
# 按账号补定代理评级的网页（手册第一步，10/26 定）：对照表按平台定级，但文章要看是哪个账号发的，
# 政府或稿源单位的官方账号定 A，确认不了主体的定 D，其余定 C。包括：对照表里“按账号判断”的（公众号）、
# 依据为“自媒体平台”的（百家号、头条、微博、抖音等，见 domains.load_account_platforms），以及下面三种。
ACCOUNT_MAIN = {"dy.163.com", "mbd.baidu.com", "haokan.baidu.com", "k.sina.com.cn", "k.sina.cn"}  # 对照表里没单列的入驻号站点
ACCOUNT_REG = {"weibo.cn", "xhslink.com", "b23.tv"}       # 微博移动版、小红书和 B 站的短链接
ACCOUNT_PATHS = {"163.com": "/dy/", "sohu.com": "/a/"}     # 门户里按路径认的网易号、搜狐号
# 腾讯新闻（qq.com）上的企鹅号和腾讯自己的稿件从链接分不出来，仍按门户定级。
# 采纳拆成三项，每项单独判（10/26 定，同步清单 C-3）
ADOPT_ITEMS = ["品牌提及", "主张复述", "引用支持"]
ADOPT_OPTIONS = ["是", "否", UNSURE, "不适用"]
YES_NO = ["是", "否"]
SAMPLE_MARK = "示例行"   # 模板第 2 行的示例，读入时跳过
SAMPLE_ANSWER = "（在这里粘贴完整回答）"
SAMPLE_TITLE = "（示例）"
OTHER_TYPE = "无法打开或其他"   # 这一类可以不填页面判定
BY_ACCOUNT = "按账号判断"       # 微信公众号：代理评级按账号逐条补定

# 决策规则的阈值，来自《GEO 预实验方案》的“分析与决策规则”
JACCARD_HIGH = 0.6       # 两轮重合度中位数不低于它：正式实验测 2 轮
JACCARD_LOW = 0.4        # 低于它：至少测 3 轮；App 与网页低于它：两种界面都测
KAPPA_GOOD = 0.7         # 不低于它：规则直接使用
KAPPA_OK = 0.6           # 0.6–0.7：修订后使用；低于 0.6：重写规则
COVERAGE_MIN = 0.70      # 自动分级覆盖率低于它：扩充域名对照表
STRICT_CASES_MIN = 10    # 严格口径错配网页（按去重网址计）至少这么多个：错配分析放大做
ACCOUNT_GAP = 0.10       # 交叉核对重合度比两轮重合度低 0.1 及以上算“明显更低”（同步清单 C-11，10/22 定）

MAX_MINUTES = 60         # 一个回答的耗时超过它，merge 提示核对开始、结束时间

# 样本量估算
Z = 1.96
MARGINS = (0.03, 0.05)   # 想要的置信区间半宽

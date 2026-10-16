# 分析脚本

`analysis/pilot/` 处理预实验数据：合并队员的记录表，生成标注工作簿，算标注一致性和评级错配，写《预实验分析报告》。沙盒实验的分析以后另建目录。

## 准备

需要 Python 3.10 以上：

```
pip install -r analysis/requirements.txt
```

命令都在仓库根目录运行。队员填好的记录表放在 `data/pilot/`（文件名见 `data/README.md`），输出都写到 `data/pilot/out/`。

## 五个步骤

| 步骤 | 命令 | 输出 | 之后谁做什么 |
|---|---|---|---|
| 1 合并 | `python -m analysis.pilot merge` | `answers.csv`、`citations.csv`、`plan.csv`、`合并检查.md` | 按`合并检查.md`改记录表，重跑，直到没有问题 |
| 2 准备标注 | `python -m analysis.pilot prepare` | `pages.csv`、`标注_主标注.xlsx`、`标注_副标注.xlsx` | 两位标注员各填自己的工作簿 |
| 3 一致性 | `python -m analysis.pilot kappa` | `kappa.json`、`一致性.md`、`裁决.xlsx` | 项目负责人填裁决表 |
| 4 定稿 | `python -m analysis.pilot finalize` | `pages_final.csv`、`citations_final.csv`、`定稿检查.md`、`采纳判定.xlsx` | 判定人填采纳判定表 |
| 5 报告 | `python -m analysis.pilot report` | `预实验分析报告.md`、`重合度明细.csv` | 写预实验报告 |

合并完、标注前也可以先跑 `report`，看前三部分（能否采到引用、两轮重合度、自动分级覆盖率）。

先试一遍：`python -m analysis.pilot demo` 用模拟数据把五步跑一遍，模拟数据放在临时目录，不碰 `data/`，报告开头注明“模拟数据”。

## 规则

- **网页去重**：按规范网址。统一成 https，主机名小写，去掉锚点和统计参数（`utm_*`、`spm`、微信的 `chksm`、`scene` 等），其余参数排序。同一网页只标一次。
- **双人标注**：按“平台×领域”分层，每层抽 20%（至少 1 个），随机种子 20261026；其余网页轮流分给两位标注员。标注工作簿里看不出哪些网页是双人标注。
- **一致性**：内容类型、内容级等级各算一个未加权的 Cohen's κ，结论按较低的一个，阈值同《GEO 预实验方案》。域名级人工修正、内容类型、内容级等级三项中有一项不同，就进裁决表。
- **评级错配**：严格口径、宽口径的定义同《GEO 标注手册（第一版）》。分析时，页面打不开、或者域名级最终不是 A–D（“待定”“按账号判断”没有改）的引用，判断不了是否错配，不计入分母。
- **自动分级覆盖率**：同时报告不算“按账号判断”的口径，决策按这个口径。微信公众号只能逐条看账号，扩充对照表也提高不了这部分。
- **置信区间**：按题整组重抽样 2000 次，随机种子 20261026。
- **重跑**：标注工作簿已经存在时，`prepare` 不会覆盖（除非加 `--force`，已经填的会丢）；`kappa`、`finalize` 重跑时保留已经填好的裁决和采纳判定。改了 `pilot/domain_map.csv`：标注还没定稿的从 `merge` 重跑，已经定稿的从 `finalize` 重跑。

## 文件

| 文件 | 内容 |
|---|---|
| `pilot/config.py` | 路径、随机种子、选项和决策规则的阈值 |
| `pilot/domains.py` | 主域名、注册域名、规范网址、域名级自动判定（规则与记录模板的公式一致） |
| `pilot/metrics.py` | Jaccard、Cohen's κ、按题整组 bootstrap、组内相关系数、样本量公式 |
| `pilot/workbooks.py` | 读记录表；写、读标注工作簿、裁决表、采纳判定表 |
| `pilot/pipeline.py` | 五个步骤 |
| `pilot/simulate.py` | 模拟数据和 `demo` |
| `tests/` | 测试：`python -m pytest analysis/tests` |

# v1.1 修改与离线验收

验收只用虚构示例、`tests/fixtures/` 和假模型。测试拦截网络连接；没有调用真实接口，没有创建正式开发集或测试集，没有提交或推送。

本轮使用 Python 3.11.9，沙盒完整测试 108 项、仓库现有 `analysis/tests` 60 项，共 168 项全部通过，无失败或跳过。禁用字节码和 pytest 缓存，运行产物仅写入独立临时目录。分析脚本及其测试文件未修改。

## 第 10 节清单

| 条目 | 检验方式 | 结果 |
|---|---|---|
| 1 测试通过且离线 | Python 3.11.9，完整沙盒测试；网络连接由测试拦截 | 108 项通过，0 失败、0 错误、0 跳过；另有 analysis 60 项通过 |
| 2 两道示例贯通 | `test_examples_complete_blind_offline_flow_and_determinism` 调用全部命令并传 `--dry-run`；静态假评分导入 | 28 个回答，校验至指标输出 |
| 3 假材料最终全链 | `test_fake_development_and_final_batch_match_hand_calculation`：开发评分、选参、封存、最终批次、评分、指标 | 开发 28、测试 24 回答；选择 W2/P1；采纳、正确率、误拦和判级混淆矩阵与静态手算一致 |
| 4 固定种子 | 两个独立演练目录逐任务比较入选页；额外检验题目顺序不改变 bootstrap | 入选页完全相同，区间可重复 |
| 5 盲评与映射 | 检查工作簿列、工作表与 key 唯一性；评分输入身份变更应拒绝 | 无配置/条件/隐藏元数据，映射完整可还原 |
| 6 调用前拒绝 | 11 类变更与状态异常，假客户端调用即使测试失败；另测真实双进程竞争、中断恢复、死锁恢复及异批次日志 | 哈希/冻结/完成/锁异常均拒绝；成功任务不再生成 |
| 7 离线计费与预算 | 固定 token 手算，覆盖缓存命中、高峰边界、周末、节假日；检查 plan 假设 | 与手算一致；估算列明 token、时段、缓存和重试假设 |
| 8 密钥 | 全文扫描常见凭据形状；SDK 异常用假对象验证仅输出异常类型 | 未发现真实密钥；无密钥也能完成全部验收 |

额外覆盖：无页面入选、引用括号和非法编号、分类四次总请求预算与未定级、缓存失效、共享缓存的冷成本、缺失评分、未知采纳上下界、分歧裁决、30% 抽查不足时补评、各级选参并列与无可行配置。

## 第一轮评审逐条处理

| 意见 | 修改与验证 | 结果 |
|---|---|---|
| 必须 1：选参后仍可 classify | `test_workflow_review.py`：选参后分别尝试 classify/run，拒绝且文件哈希不变、未创建客户端；随后最终批次成功。另验证改动、新增、删除冻结文件时，错误逐个列出相对文件名（含源代码） | 通过 |
| 必须 2：未跑完即生成评分表 | `test_sheet_review.py`：模拟一次失败，27/28 时 sheet 拒绝且没有 scoring 目录；补跑至 28 后生成成功；另检验同数量但任务组合错误 | 通过 |
| 必须 3：接口检查会冻结配置 | `test_workflow_review.py`：假的 SDK 分别模拟成功与失败，smoke 总共只发两次单次调用；仅新增 dryrun/smoke 文件，不写缓存、正式产物或冻结；另验 --dry-run | 通过 |
| 必须 4：绝对路径妨碍迁移 | `test_workflow_review.py`：复制整个临时项目后移动旧副本，使旧路径失效；选参后迁移仍可 final，最终批次后迁移仍可 sheet/metrics，手算结果一致。selection/session 存相对路径，最终签名不带目录 | 通过 |
| 建议 5：重试间隔 | `test_llm_review.py`：记录假 SDK 的 sleep 参数，验证 2/4/8、Retry-After 秒数与 HTTP 日期、无效头回退、四次共享预算和失败不缓存 | 通过 |
| 建议 6：测试预算规划 | `test_workflow_review.py`：移走假测试材料和清单，禁止正文加载、清单验证和客户端创建；按 10 题、2 重复、40 判定及入选配置估算，费用与手算一致；另验无可行配置和未选参拒绝 | 通过 |
| 建议 7：可缺 reason | `test_llm_review.py`：缺 reason / 空 reason / 非文本 reason 接受为空字符串，一次成功并可命中缓存；非法类型和等级仍重试并未定级 | 通过 |
| 建议 8：Markdown 信息不足 | `test_report_review.py`：H/L 分层手算、缺评分的分母、判级准确率、未定级与缺判定记录均在报告中核对 | 通过 |
| 建议 9：封存网站哈希与日志 | `test_workflow_review.py`：首次与重复 seal 均打印正确 sites_sha256；`test_sheet_review.py`：jieba 冷初始化不打印启动信息 | 通过 |

需求说明第 8 节已明确允许在测试集拷入前执行 `seal` 和 `plan`；`plan --split test` 在提交 `selection.json` 后运行，不读取测试集正文或清单。本轮未修改需求说明。

## 第二轮评审补充

| 意见 | 修改与验证 | 结果 |
|---|---|---|
| Retry-After 上限 60 秒 | 共用退避函数将有效服务端延迟截断到 60 秒。假 SDK 对回答与判定分别返回 3600 秒的头，均只等待 60 秒、最多请求四次；HTTP 日期超限同样截断，短延迟及 2/4/8 秒回退保持不变 | 通过 |
| H/L 分表简化 | 每个“配置 × 类型”一行，8 个主要指标作列。测试核对两配置 × 两类型恰好四行、指标顺序、手算均值及 NA；details JSON 与原指标计算结果逐字节一致，分层题数、回答数、缺失数和区间仍完整保留 | 通过 |

README 与本文件已改为需求说明第 8 节的现行流程。未打开正式测试集、未调用真实接口；交付前清理并复核 `__pycache__`。

运行结果保存在忽略目录 `dryrun/`。当前提供的项目副本没有 `.git`：无法核实聊天中提到的分支，正式选参会拒绝缺少 Git 元数据；真实 Git 冻结与接口运行需要在项目的实际检出中进行。本次没有以任何方式绕过正式保护。

## 第一轮改动文件（历史）

全部位于 `sandbox/`；原 `materials/sites.csv` 未改：

- 命令与工具：`sandbox/cli.py`、`sandbox/common.py`。
- 流程与保护：`sandbox/experiment.py`、`sandbox/selection.py`。
- 检索和接口：`sandbox/retrieval.py`、`sandbox/llm.py`。
- 人工评分与指标：`sandbox/scoring.py`、`sandbox/metrics.py`。
- 新增测试：`tests/test_workflow_review.py`、`tests/test_sheet_review.py`、`tests/test_llm_review.py`、`tests/test_report_review.py`。
- 说明：`README.md`、本文件。

受保护的 `docs/`、`analysis/`、`pilot/`、`AGENTS.md` 和 `materials/sites.csv` 已与开始前逐文件 SHA-256 对比，保持一致。未读取正式测试集，未修改正式开发材料、配置、提示词、示例或 fixtures。

## 第二轮改动文件

以下路径相对仓库根目录：

- `sandbox/sandbox/llm.py`
- `sandbox/sandbox/metrics.py`
- `sandbox/tests/test_llm_review.py`
- `sandbox/tests/test_report_review.py`
- `sandbox/README.md`
- `sandbox/ACCEPTANCE.md`

## 重现

在 Python 3.11 环境、`sandbox/` 目录中：

```powershell
python -m pip install -r requirements.txt
python -m pytest tests -q
```

只跑完整命令验收与保护：

```powershell
python -m pytest tests/test_acceptance.py tests/test_protection.py -q
```

交互式示例步骤、评分文件路径及需求解释见 `README.md`。

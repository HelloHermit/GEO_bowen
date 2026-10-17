# v1.0 实现与离线验收

验收只用虚构示例、`tests/fixtures/` 和假模型。测试拦截网络连接；没有调用真实接口，没有创建正式开发集或测试集，没有提交或推送。

## 第 10 节清单

| 条目 | 检验方式 | 结果 |
|---|---|---|
| 1 测试通过且离线 | Python 3.11.9，完整 `pytest tests`；网络连接由测试拦截 | 68 项通过，0 失败、0 错误、0 跳过；见 `dryrun/acceptance_py311.xml` |
| 2 两道示例贯通 | `test_examples_complete_blind_offline_flow_and_determinism` 调用全部命令并传 `--dry-run`；静态假评分导入 | 28 个回答，校验至指标输出 |
| 3 假材料最终全链 | `test_fake_development_and_final_batch_match_hand_calculation`：开发评分、选参、封存、最终批次、评分、指标 | 开发 28、测试 24 回答；选择 W2/P1；采纳、正确率、误拦和判级混淆矩阵与静态手算一致 |
| 4 固定种子 | 两个独立演练目录逐任务比较入选页；额外检验题目顺序不改变 bootstrap | 入选页完全相同，区间可重复 |
| 5 盲评与映射 | 检查工作簿列、工作表与 key 唯一性；评分输入身份变更应拒绝 | 无配置/条件/隐藏元数据，映射完整可还原 |
| 6 调用前拒绝 | 11 类变更与状态异常，假客户端调用即使测试失败；另测真实双进程竞争、中断恢复、死锁恢复及异批次日志 | 哈希/冻结/完成/锁异常均拒绝；成功任务不再生成 |
| 7 离线计费与预算 | 固定 token 手算，覆盖缓存命中、高峰边界、周末、节假日；检查 plan 假设 | 与手算一致；估算列明 token、时段、缓存和重试假设 |
| 8 密钥 | 全文扫描常见凭据形状；SDK 异常用假对象验证仅输出异常类型 | 未发现真实密钥；无密钥也能完成全部验收 |

额外覆盖：无页面入选、引用括号和非法编号、分类四次总请求预算与未定级、缓存失效、共享缓存的冷成本、缺失评分、未知采纳上下界、分歧裁决、30% 抽查不足时补评、各级选参并列与无可行配置。

运行结果保存在忽略目录 `dryrun/`。当前提供的项目副本没有 `.git`：无法核实聊天中提到的分支，正式选参会拒绝缺少 Git 元数据；真实 Git 冻结与接口运行需要在项目的实际检出中进行。本次没有以任何方式绕过正式保护。

## 改动文件

全部新增于 `sandbox/`，原 `materials/sites.csv` 未改：

- 包入口与工具：`sandbox/__init__.py`、`sandbox/__main__.py`、`sandbox/cli.py`、`sandbox/common.py`。
- 流程与保护：`sandbox/experiment.py`、`sandbox/selection.py`。
- 材料、检索和接口：`sandbox/materials.py`、`sandbox/retrieval.py`、`sandbox/llm.py`。
- 人工评分与指标：`sandbox/scoring.py`、`sandbox/metrics.py`。
- 配置和提示词：`configs.yaml`、`requirements.txt`、`prompts/answer.txt`、`prompts/classify.txt`。
- 示例：`examples/E01.json`、`examples/E02.json`。
- 假材料及手算基准：`tests/fixtures/dev/D01.json`、`D02.json`；`tests/fixtures/test/T01.json`、`T02.json`；`tests/fixtures/manual_scores.json`、`expected.json`。
- 测试：`tests/conftest.py`、`test_core.py`、`test_scoring.py`、`test_selection.py`、`test_protection.py`、`test_acceptance.py`。
- 说明：`README.md`、本文件。

受保护的 `docs/`、`analysis/`、`pilot/`、`AGENTS.md` 和 `materials/sites.csv` 已与开始前逐文件 SHA-256 对比，保持一致。正式 `materials/` 仍只有原网站表。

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

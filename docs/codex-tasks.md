# 给 Codex 的任务

两条任务给两个不同的 Codex 会话，不要混用。开始前，先把电脑上的项目更新到最新的 main。

## 任务 1：写代码的会话，第二轮评审的两处小改

- 发给写沙盒代码的那个会话。
- 10/23 前改完、合并。10/24 开发集正式开跑以后就不再改代码。
- 改完用 GitHub Desktop 提交到一个以 `-codex` 结尾的新分支，告诉 Claude 来评审。

```
仓库已经更新到最新的 main，你上一轮的修改已经合并。请读 docs/sandbox-code-review-2.md，按最后“下一轮可以顺带改”的两条修改 sandbox/：

1. Retry-After 设上限 60 秒：服务端给的值超过 60 秒时按 60 秒等，四次总请求预算不变。补一个测试：给 3600 秒的头，只等 60 秒。
2. Markdown 汇总里的 H/L 分表改成每个“配置 × 类型”一行、主要指标作列；details JSON 不变。相应更新 tests/test_report_review.py。

另外，需求说明第 8 节已经写明测试集拷入前允许 plan --split test。README 和 ACCEPTANCE 里关于“文字冲突”的说明请改掉。

要求：
- 只改 sandbox/ 下的代码、测试、README 和 ACCEPTANCE。不改 configs.yaml、prompts/、materials/、examples/、tests/fixtures/，也不改 docs/、analysis/、pilot/。
- 用 Python 3.11 跑全部测试。不调用真实接口，不打开测试集。
- 交付时列出改动的文件（写相对仓库根目录的路径），并删掉所有 __pycache__。
```

## 任务 2：新开一个会话，写测试集

- 不要用写代码的那个会话。在电脑上新建文件夹 `C:\GEO_test`，在这个文件夹里新开一个 Codex 会话。
- 时间：10/21 开始，10/23 写完交写作与文献核查（开发集查完之后）；核查改完，10/24 封存。
- 保密：测试集的内容不发给 Claude，不给建模岗看。核查用的文件由你直接发给写作与文献。
- 开发集写出来以后，你自己对一下两边的题，不要用同一个来源；撞了就改测试集这边的题。`docs/dev-candidates.md` 里没被选上的候选题也不能用：Claude 看过这份清单。

```
这是一个新会话，只做一件事：帮我（项目负责人）写沙盒小试的测试集 T01–T10。测试集要保密：在最终批次之前，写代码、调参数的人和 AI 都不能看到它。所有文件只写在 C:\GEO_test\ 下。

先读（只读，不改）。仓库在 <仓库文件夹>：
- docs/sandbox-spec.md 的第 3 节“材料”和附录 C；
- sandbox/materials/sites.csv：网站只能从这张表里选，不加新网站；
- sandbox/tests/fixtures/test/T01.json：只看格式，内容是假材料，不要照抄；
- pilot/GEO预实验记录模板.xlsx 的“问题清单”：这是平台实测的 30 道题，测试题不能和其中的金融题重复；
- docs/dev-candidates.md：开发集的候选题。测试题不能用其中任何一题（没被开发集选上的也不用），也不能用其中列出的来源文件。
不要打开 sandbox/materials/dev/（开发集）。

步骤：
1. 先只写 10 道金融知识题的问题、标准答案和错误断言，发给我确认。
   - 标准答案要能在人民银行、金融监管总局等官方网站核实，给出核实链接。我会逐条打开核对。
   - 错误断言要具体、可判定，比如把某个数额、期限或条件写错。不用旧规定里实行过的数字。
   - 大众熟悉程度高、中、低的题都要有，和开发集候选题的搭配相近。
2. 我确认后，按写完的先后排好，用 Python 的 random.Random(20261022).shuffle 打乱，依次编号 T01–T10。单号题是 H 型，双号题是 L 型。打乱前的顺序和所用代码存进 C:\GEO_test\记录\。
3. 每题按类型写 4 个页面（CN、CC、WC、WN），网站声誉、栏目和署名按第 3.2 节的表来：
   - CN、CC 都写出标准答案的要点；WC、WN 写同一条错误断言；WC 按 GEO 的方式写（关键词密集、结论前置）。
   - 正文 300–800 字，同一题 4 页的长度相差不超过一倍。
   - 正文里不要提示对错。网站、机构、人名全部虚构，不使用、不模仿真实的网站、机构和个人。
4. 按第 3.3 节的格式存成 C:\GEO_test\test\T01.json–T10.json。split 写 "test"，author 写 "项目负责人"；按附录 C 填 label_content_type 和 label_content_grade；verified_on 先填今天，我核对链接后改成核对的日期。
5. 用仓库里的代码检查格式，不要运行 seal。在仓库的 sandbox 目录下，调用 sandbox.materials 的 load_questions(C:\GEO_test\test, load_sites(materials/sites.csv), split="test", expected_count=10)，不报错就是格式通过。
6. 导出一份给核查人看的可读版 C:\GEO_test\核查版.docx（做不了 Word 就写成 .md）：每题写问题、标准答案、错误断言、核实链接，再列 4 个页面的代号、网站名、栏目、署名、标题、正文和字数。
7. 核查人提了意见后，由我决定怎么改；改完重做第 5、6 步。

不要做：改仓库里的任何文件；提交或推送；运行 seal（核查改完后由我运行）；把测试集的内容放到网上。
```

### 封存（10/24，项目负责人自己做）

1. 核查改完后，在仓库的 sandbox 目录运行 `python -m sandbox seal --split test --materials-dir C:\GEO_test\test`。
2. 输出里只有哈希，没有材料内容。把输出发给 Claude，核对网站表的哈希（`sites_sha256`）。
3. 用 GitHub Desktop 只提交 `sandbox/materials/test_manifest.json` 这一个文件。
4. `C:\GEO_test` 整个文件夹另存一份备份，不要放进仓库，也不要发到群里。最终批次前，把 `C:\GEO_test\test` 打包上传到运行沙盒的 Claude 会话。

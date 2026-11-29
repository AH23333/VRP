# MCP 可用性题集 — LLM 工具使用验收（CC2+CC3）

> 立项来源：构想v13 §CC2（CC2）；构想v14 §EE5（CC3，#251）。
> 性质：**验收配套文档**——LLM 用得好不好的只读 eval（题集 + 对答案脚本），
> B+ chat 工具环落地后的首个 LLM 验收场景配套（CC2）；EE5 安全候选
> 消费面（vrp_query sinks/taint_candidates）的验收配套（CC3）。
> 范式源：anthropics/skills mcp-builder Phase 4 evaluation（六要求范式）。

## 1. 是什么/为什么

现有 verify/smoke 与 `tests/test_mcp_server.py` 只验"工具对不对"（协议面：
工具注册、形状、错误语义、isError 面归零）；本件验"LLM 用得好不好"（真实
可用性：拿到工具能否答对开发者真会问的问题）。二者分工：

- `tests/test_mcp_server.py`：协议面守卫（工具名集合/入参边界/成功形状错误）
- 本题集：使用面验收（多步工具链、钻取、诚实空集、过滤伪信号）

## 2. 六要求逐条映射

| 要求 | 题集落地 |
| --- | --- |
| 独立 | 每题自足：题面自带文件/符号全名，无需会话上下文 |
| 只读 | 答题只许 `vrp_query`/`dossier`；harness 与判分器**永不写 facts.db**（ro 纪律，curate 注入禁止）——q10 因此是诚实空集题（无 curated slice，答 `[]` 而非虚构） |
| 复杂 | 多步工具链：search 拿 fid → callers/callees/path/symbol 钻取；q04 还须按邻居 `type` 字段过滤索引器伪符号边（DEFINES/IMPORTS） |
| 真实 | 死代码/未测函数/近似重复对/依赖路径/架构分区——重构现场真会问 |
| 可验证 | 单答案客观判：数字/名单/分区名（`vrp/mcp_eval_questions.json` 钉死） |
| 稳定 | 答案只锚定确定性字段（符号数/全名/路径/分区/类别）；禁时间戳/git head/绝对路径 |

## 3. 怎么跑（三步）

```text
1) python -m vrp.mcp_eval prepare [--out DIR]
   建夹具（todo-app，确定性迷你项目）+ git init + 全链 run_pipeline，
   打印 10 题与连接提示；缺省放系统临时目录 vrp-mcp-eval/ 下
2) 连 MCP 答题：vrp mcp <fixture 路径>
   LLM 只用读工具（vrp_query/dossier）作答，把答案写成 answers.json：
   {"<题 id>": <答案>, ...}
3) python -m vrp.mcp_eval check answers.json
   离线对答案（对比 questions.json 钉死 expected，不重跑管道）
```

夹具契约（问题锚点，`vrp/mcp_eval.py::_write_fixture` 确定性产出）：

- 跨模块链 `app/main.py`→`app/cli.py`→`app/store.py`→`app/models.py`
  （main→run→add_item→make_item，供 path/callers/callees 题）
- 死函数 `app/utils.py::legacy_backup`（v_dead_code 恰一命中）
- 近似重复对 `report_a.render_summary` / `report_b.format_summary`
  （函数体逐字节相同仅改名，similar_to jaccard=1.0）
- 无测试覆盖函数 `app/store.py::remove_item`（被 cli.run 调用但无 test_linkage）
- `tests/test_store.py` 两条真实 pytest 测试
- 所有列表类答案 ≤5 项（避开工具 limit/_LIST_CAP 截断）

## 4. 判分语义

- 数字精确；字符串 trim 后精确（大小写敏感）；列表 order-insensitive
  （逐元素 trim）；缺答=错；多答=警告不计分
- 输出逐题 `✓/✗` + `score: N/10`；rc=0 全对否则 1
- 真值口径：`tests/mcp_eval_truth.py::recompute_truth` 经真实 MCP 工具面
  （build_server + ClientSession + vrp_query）重算——真值必须等于 LLM 眼中
  工具的返回，禁止绕过 MCP 层直查 sqlite 钉答案；重算器在 tests/ 而非
  vrp/：BB5 census 钉死 vrp 运行时 asyncio 零使用（并发归并确定性
  checklist），MCP 客户端协议驱动属测试/评估工具面

## 5. B+ 配套关系

B+ chat 工具环让 LLM 在会话内经 MCP 消费 vrp 十一件工具；本题集是该
工具环的验收尺——工具环改动（instructions 措辞、budget 收缩、错误形状）
若伤可用性，会在本题集的判分面显形。跑 LLM 答题评估前先过
《A-B评估协议-防侧信道.md》（控制臂封 CLI+MCP 同源面，P1-P5）。

## 6. 维护纪律（漂移警报）

`tests/test_mcp_eval.py::test_drift_alarm` 逐题对账
`recompute_truth == questions.json 钉死 expected`：

- 测试变红 = 管道改了答案（索引器/ETL/nav 行为变化）——**不许改测试迁就**；
  失败信息含重算值（recompute_truth 经工具面），据此人工重钉
  `vrp/mcp_eval_questions.json` 的 expected，并在交接文档记一笔
- 夹具改动同样走此流程：改 `_write_fixture` → 跑 prepare → 重钉 → 记交接
- questions.json 是单一真值源（committed）；文档与本文件不复制答案，
  防双源漂移

## 7. CC3 安全面题集（EE5，#251）

CC2 验"通用导航工具用得好不好"；CC3 验 EE5 安全候选消费面（LLM 安全
审查场景）——同框架（harness+钉死真值+漂移警报+防侧信道），换题集与
夹具：

- **命令**：`python -m vrp.mcp_eval_cc3 prepare|check`（缺省临时目录
  `vrp-mcp-eval-cc3/`）
- **夹具 sec-app**（`vrp/mcp_eval_cc3.py::_write_fixture` 确定性产出，
  9 源文件）：入口链 `sec_app/entry.py` 模块→`main`→三条入口可达 sink
  （`admin.run_command` subprocess shell=True high / `admin.load_blob`
  pickle.loads high / `admin.hash_token` hashlib.md5 low）；死码 sink
  `legacy.legacy_run`（os.system medium，v_dead_code 恰一+入口不可达）；
  `pure.py` 零候选（诚实空集探针 c06）；`tests/test_admin.py` 一条真实
  测试；安全候选由 `s2_secscan.scan` 直跑入 facts.db（与 `vrp s2` 同
  findings 产物，纯 stdlib）
- **九题**（c01-c09）：候选总量/规则面/可达锚/可达链/不可达规则集差/
  干净模块零候选/severity/死码 sink/symbol 钻取 finding kind——工具
  链覆盖 sinks+taint_candidates+search+symbol+facts
- **钉死真值**：`vrp/mcp_eval_cc3_questions.json`（单一真值源）；
  重算器 `tests/mcp_eval_cc3_truth.py::recompute_truth`（真实 MCP 工具
  面，防侧信道同 §4）；漂移警报
  `tests/test_mcp_eval_cc3.py::test_drift_alarm`（变红=管道改了答案，
  人工重钉+记交接，不许改测试迁就）
- **判分**：复用 CC2 `mcp_eval.grade`（数字精确/字符串 trim/列表
  order-insensitive/缺答=错/多答警告）

# 设计稿-B6-GMH 双向集成（B6 激活+静态↔动态互证面）

> **状态**：**已收尾（砍尾裁决 D7，2026-11-30）**。通用面全部落地：
> **B6-1（`vrp logs`）#267**、**B6-2（GMH 适配器×2，GMH f973d2a 首录）**、
> **B6-4' dogfood/多仓实测（#269-271：通用采集器+case_index+crosswise 四方对账，
> 6+ 仓实测全绿——含 MarketTwin/curd/CookMyFridge 全链与 ruff/opencode 等静态面）**。
> **D7 砍尾裁决（用户 2026-11-30）**：用户从未要求"GMH 双向集成"——原话仅
> "将来 VRP 可作为 MCP 接入 GMH"；GMH 定位=测试项目，非集成对家。B6-3
> （--exclude 卷宗回灌 GMH 侧）/B6-4 GMH 侧（案卷导出+101 真实案卷 recall 实测）/
> GMH 采集器 `__init__` bug 修复三件全砍，零技术损失（通用面已在 6+ 仓验证自洽）。
> **触发**：B6 触发条件"依赖真实日志样本，dogfood 面窄"——GMH（git-manage-harness，
> `D:\Visual Studio Code\Something\git-manage-harness`，origin=AH23333/GMH.git）为
> 事件溯源仓，append-only JSONL 事件流=真实日志样本，条件兑现。
> **勘察时点**：2026-11-30（GMH HEAD `f05b88f`；VRP HEAD `6e013b8`）。

## 1. 现状与增量（诚实盘点）

### 1.1 VRP 侧已有面

- `vrp traces`（#144 B 件，vrp/traces.py）：运行时调用证据摄取——输入
  `{"traces": [{"path": [qn, ...]} | {"caller": qn, "callee": qn, "count": n}], "label": "..."}`，
  qn 键存 `runtime_calls` 表（per-label 整批替换，reindex-proof），对账三分类
  agreed/observed_only/static_only（vs 静态 SLICE_EDGE_TYPES 边）。**采集器不在 VRP**
  （哲学：VRP 只记录外部观测，同 freeze）。
- B6（构想v10 §B6 异常/日志聚类）：**零代码**。原判定"学 Drain 模板树思想+造模板→模块
  归属，日志导入格式先用 Sentry JSON 导出；中-高成本；依赖真实日志样本"。
- VRP 静态卷宗 on GMH（docs/整理/VRP管道静态分析卷宗-2026-11-30.md，判卷基线 GMH
  `5dcbbc7`）：findings 6,195 其中 5,720（92%）为 docs 生成 HTML 噪音——**#264 `--exclude`
  已修此面**；真信号：B101 assert 守卫 4 处（-O 剥离与 fail-closed 卖点张力）、B603 git
  裸名 partial executable path、P4"先造后接线"四簇、VP-01/02 pass-swallow。
- MCP 接入指南（#265，docs/评估/MCP接入指南.md）：外部 MCP 客户端接 vrp 11 工具指南——
  GMH 侧恰有 `McpGateway`（MCP spawn 网关）可作消费方。

### 1.2 GMH 侧勘察事实（一手）

- **定位**：AI 开发代理自我管理框架——事件溯源（append-only JSONL）+ 内容寻址存储 +
  PEP/PDP 分层裁决管制 AI 输出与 Git 操作。
- **事件流（B6 摄取对象）**：JSONL 行格式钉死（一行一事件/`ensure_ascii=False`/UTF-8/
  LF；per-writer 分片；src/harness/substrate/event_store.py）。事件形状（tests/golden/
  torn_tail_corpus/clean.jsonl 实样）：
  `{"schema_version", "event_type"（v2=四位编号串，registry 收编）, "hlc": {"wall_ms", "logical"},
  "seq", "writer_id", "uuid_v7", "intent", "decision"（对象|null）, ...payload}`。
- **动态证据面**：906 pytest（实测 collect 2026-11-30）；尺 `tools/recall_recheck.py`
  46 判据（逐条 HOLD/FIXED/ERR，exit code）；审计线 24+卷/案 101 两口径（docs/loomy-found/）；
  B0 整改施工总表 14 项待拍板。
- **审计线预定点⑦**（docs/loomy-found/审计线交接文档 §2）：`.codebase-memory/`、`.vrp/`
  工具仓自身的账外物卫生——**与本批落位相关**（GMH 侧 VRP 产物卫生面有对家在管）。

### 1.3 增量主张

四件集成，双向各两件：

| # | 向 | 件 | VRP 增量 | GMH 增量 |
|---|---|---|---|---|
| A | GMH→VRP | B6 日志摄取激活 | `vrp logs` 摄取命令+日志表（**D1 定形**） | 事件流→VRP 通用日志格式适配器 |
| B | GMH→VRP | traces 激活 | 零（`vrp traces` 已备） | pytest 调用对采集器→traces JSON |
| C | VRP→GMH | 静态卷宗回灌 | 零（`--exclude` 已备） | `--exclude docs/**` 重跑出新卷宗入库 |
| D | 双向 | 静态↔动态互证面 | 互证对账命令/视图（**D4 定形**） | 案卷/尺/事件三方对账消费 |

## 2. 参照源码重读记实（file:line）

- vrp/traces.py:100 `ingest_traces`——qn→fid 单遍解析、per-label 整批替换、三分类收据；
  收据面（agreement/skipped_unresolved/unresolved_sample）即互证面雏形。
- vrp/traces.py:11-13——"生产者外部（pytest 插件/profiler/agent 手记；采集器不在本批）"：
  采集器归 GMH 侧的原设计预留。
- src/harness/substrate/event_store.py:3-5（GMH）——JSONL 行格式钉死三律；
  src/harness/protocol/schema.py:6-9——v2 event_type 编号串+decision 对象形，upcast_line
  兼容历史英文名（**适配器必须过 upcast 后取编号串，防历史 alias 漂移**）。
- src/harness/integration/mcp_gateway.py:1-15（GMH）——spawn 环境凭证键剥除+代理地址
  下发；VRP MCP server 若经 GMH 网关拉起，`VRP_*_BIN` 等环境键不受剥除影响（无凭证
  marker），`vrp mcp` 可直挂。

## 3. 件 A 设计：B6 日志摄取激活（`vrp logs`）

**红线前置**：VRP 不硬编码外部仓私有格式（通用工具红线）——GMH 事件格式知识只能
落在 GMH 侧适配器，VRP 只定义**中立日志 JSON**。

### 3.1 VRP 侧：中立格式+摄取+聚类

- **输入**（中立日志 JSON，与 traces 同哲学）：
  `{"events": [{"ts": int_ms, "kind": str, "module": str, "level": "info"|"warn"|"error",
  "template": str, "attrs": {...}}], "label": "..."}`——`template` 为**已模板化文本**
  （Drain 思想的产物），模板化本身**不在 VRP**（同 traces 采集器不在 VRP：模板化是
  采集侧职责，VRP 记录+归类+对账）。
- **存储**：新表 `runtime_logs`（label/kind/module/level/template/count/first_ts/last_ts，
  qn 无关——日志行不带符号面，module=仓相对文件路径或模块名，可空）；per-label 整批
  替换（traces 同型幂等）；经 OWNED_TABLES 快照回灌存续（若走 facts.db）或独立
  `.vrp/logs.db`（**D1a**）。
- **对账面（互证第一桩）**：module×level 聚合 vs 静态 findings 面加权——"哪个模块在
  运行时最痛"×"静态病理浓度"四象限（双高=优先处置；动高静低=xcheck ca_only 型信号；
  静高动低=候选未发生）。
- **B6 原文对齐**：模板→模块归属=输入自带（module 字段）；"与静态病理评分加权"=对账
  面四象限；Drain 树不引入（模板化外部化，VRP 零第三方依赖红线内）。

### 3.2 GMH 侧：事件流适配器（落 GMH 仓，tools/）

`tools/export_vrp_logs.py`：读 event_store JSONL（过 schema.upcast_line 归一 v2 编号
串）→ 按 event_type+payload 形状归并为 template（如 `route_decision:{decision.decision}`
族）→ 输出中立日志 JSON（module 按 payload 内文件/组件字段映射，缺则 intent 域）。
GMH 侧自带单测；VRP 侧测试用中立格式夹具，**零 GMH 知识**。

## 4. 件 B 设计：pytest 调用对采集器（落 GMH 仓）

- `tools/collect_vrp_traces.py`（GMH 仓）：`sys.setprofile` 钩子跑 pytest 子集 →
  caller/callee qn 对（qn=Python 全限定名，与 VRP symbols.qualified_name 对齐规则在
  适配器内调准）→ traces JSON。
- VRP 零改动：`vrp traces --file ... --label gmh-pytest-<date>` 摄取，收据三分类直接
  出互证信号（observed_only=静态漏边；static_only=从未观测边）。
- 成本注记：全量 906 用例 profile 开销大，先 smoke 子集验证 qn 对齐，再谈全量。

## 5. 件 C 设计：静态卷宗回灌（GMH 仓执行）

- GMH 上 `vrp run --exclude 'docs/**/*.html'`（#264 旗标）+`vrp s2 --exclude` 重跑 →
  新卷宗《VRP管道静态分析卷宗二》落 GMH docs/整理/——92% 噪音清除后的真信号面
  （预期 findings 6,195→~475 量级，risk concentration 假热点消失）。
- 卷宗判读沿用 GMH 既有纪律（候选非缺陷，确认走复测尺/证人流程）。

## 6. 件 D 设计：静态↔动态互证面（`vrp crosswise` 或扩既有查询）

**四方对账**（VRP 内一命令聚合，只读）：

| 静态（VRP） | 动态（GMH） | 对账语义 |
|---|---|---|
| findings（s2 六引擎） | runtime_logs（件 A） | module×病理×level 四象限加权 |
| edges（CALLS 族） | runtime_calls（件 B） | traces 三分类既有面 |
| findings 候选 | GMH 审计线案卷 101 案 | 候选↔案互证表：哪些 VRP 候选被案卷佐证（如 B101 assert↔V-01/E 系）、哪些案有静态签名 VRP 漏检（**VRP recall 测量**——静态分析器的诚实自检） |
| findings/案 | 尺 46 判据 FIXED 面 | 整改消解对账（修了哪些静态候选=判据翻 FIXED） |

- 案卷对账的输入形态：GMH 侧导出案卷索引 JSON（案号/文件/行/级别/一句话），VRP 侧
  按 file_path+line 邻域 join findings——**落位裁决（D4a）**：此 join 是 VRP 通用命令
  （`vrp crosswise --cases cases.json` 中立格式）还是 GMH 侧探针脚本直查 facts.db？
  倾向前者：recall 测量是 VRP 可复用能力（任意"外部确认案卷"皆可喂），中立格式
  `{"cases": [{"id", "file", "line", "severity", "summary"}]}`。

## 7. 红线核对

- 零第三方运行时依赖：Drain3 不引入（模板化外部化）；GMH 适配器用 GMH 既有依赖面。
- 静态分析本体不动：runtime_logs 不并入 facts/edges（traces 同型独立表红线）。
- VRP 零外部仓特判：GMH 格式知识全落 GMH 侧；VRP 只见中立 JSON。
- 观测证据不改静态结论：互证面只读对账，不回写 findings/评分（评分加权是消费方
  （dossier/brief）读两表自算，非静态面污染）。
- 同 facts.db 字节级产物：logs/traces/cases 均带 label 幂等重导，产物确定性。

## 8. 实施切分与成本

| 批 | 内容 | 仓 | 估 |
|---|---|---|---|
| B6-1 | `vrp logs`（中立格式+runtime_logs 表+对账四象限+MCP/chat 面）+测试 | VRP | ✅ 已落地（#267：runtime_logs 表+OWNED_TABLES+`vrp logs` CLI+vrp_query/chat +runtime_logs 型（19→20）+17 测试） |
| B6-2 | GMH 适配器×2（export_vrp_logs+collect_vrp_traces）+GMH 侧测试+导入实录 | GMH | ✅ 已落地（GMH `f973d2a`：tools/ 适配器×2+证人 16（GMH 全量 906→922）+导入实录——golden 语料 4 事件经 `vrp logs` 摄取四象限首录；smoke 子集 152 对经 `vrp traces` 全存 0 unresolved（qn 对齐规则跨真帧全中），三分类 agreed 101/observed-only 51/static-only 9486；交接 item 34） |
| B6-3 | 静态卷宗回灌（--exclude 重跑+卷宗二成稿入 GMH docs） | GMH | 小 |
| B6-4 | `vrp crosswise`（案卷中立格式+四方对账）+GMH 案卷索引导出+互证首录 | VRP+GMH | 中 | **D6 改道 B6-4' dogfood 批已完成 #269（VRP 自消费五步全落地）；D7 砍尾：GMH 侧全砍** |

批序建议 B6-1→B6-2→B6-3→B6-4（1 是 2 的消费前提；3 独立可提前；4 依赖 1/2 落地
后的真实数据）。**本稿只批设计；每批实施前按需再确认。**

## 9. 测试面

- VRP：中立格式形状守卫/幂等重导/对账四象限真值表/crosswise join 邻域语义/
  OWNED_TABLES 存续（若入 facts.db）/MCP chat 白名单扩展——全夹具，零 GMH 真件。
- GMH：适配器 upcast 归一/golden 语料回读/qn 对齐规则；导入实录进 GMH 交接文档。
- 互守卫：两边各自 doc 记对方格式版本，格式漂移靠对方仓测试警报（零跨仓 CI 红线）。

## 10. 决策点（2026-11-30 用户已批，全案定稿）

- **D1a**：runtime_logs 落 **facts.db 新表**（已批）——OWNED_TABLES 存续、vrp 内命令
  直查；schema 迁移走 V18+ 既有承诺机制；traces 的 runtime_calls 先例同形。
- **D1b**：模板化外部化裁决（已批）——输入带 template 字段，VRP 不做 Drain 树。
- **D2**：采集器×2（日志适配+traces 采集）全落 **GMH 仓 tools/**（已批）——VRP 零外部
  仓特判红线的唯一解。
- **D3**：件 C 卷宗回灌本批连做（已批，随 B6 批序）。
- **D4a**：案卷对账走 VRP 通用命令 `vrp crosswise --cases <中立JSON>`（已批）；GMH
  案卷索引导出器落 GMH 侧。
- **D5**：`vrp logs`/`vrp crosswise` 新 CLI 子命令×2（76→78）+README/交接/MCP 指南
  同步（已批）。
- **D6（2026-11-30 用户裁决，B6-4' 批注入）**：GMH 平行线活跃（opencode/审计线并发
  推进），**GMH 项目本 session 不碰**——B6-3（卷宗二回灌）与 B6-4 GMH 侧（案卷导出+
  互证首录）**冻结待解禁**；B6-4 改道 **dogfood：消费目标 GMH→VRP 自身**（VRP 分析
  VRP）：①通用 pytest 调用对采集器落 VRP 仓（`vrp/pytest_trace_collect.py`，
  `python -m` 入口不加 CLI 子命令——D5 的 78 终面不动；被分析仓=VRP 自己，不违 D2）
  ②dogfood 库重建（新 schema 含 runtime_logs）③自 pytest 采集→`vrp traces` 摄取→
  三分类（smoke 先行，全量后议）④`vrp crosswise` 通用命令（CLI 77→78，MCP/chat 面
  20→21 型）+测试全夹具 ⑤crosswise 自库首录（cases 面喂自案卷小样本——近批已知
  自缺陷手集，recall 诚实测量）。**五步已全落地（#269）：采集器+case_index 表+
  crosswise 四方对账+CLI/MCP/chat 接线+自库首录（smoke 93 对 0 unresolved；三分类
  agreed 91/observed-only 2/static-only 14425；自案卷 5 案 corroborated 0/unmatched 5
  ——流程性缺陷静态 recall=0 诚实测量）；快测 2677 绿（+22）**。GMH 侧四步
  （卷宗二/案卷导出/互证首录/尺 FIXED 面）解禁后按原设计接续。
- **D7（2026-11-30 用户裁决，砍尾收口）**：**GMH 侧全部砍掉，不解禁**。用户澄清：
  从未要求"GMH 双向集成"——仅说过将来 VRP 可作为 MCP 接入 GMH（消费形态，非
  本稿的集成工程）；GMH 定位=测试项目。砍三件：B6-3 卷宗回灌 GMH 侧、B6-4 GMH
  侧（案卷导出+101 真实案卷 recall 实测）、GMH 采集器 `__init__` bug 修复
  （VRP 侧同名 bug 已修 #270 并经 #271 多仓实测验证，GMH 侧不再跟进）。零技术
  损失：通用面（采集器/case_index/crosswise/logs）已独立于 GMH 成立。本稿收尾。

> **实施节奏（用户裁决，2026-11-30）**：本稿批注入库即收口；B6-1（`vrp logs`）起
> 四批实施留下个 session 开工（批序 B6-1→B6-2→B6-3→B6-4，每批实施前按需再确认）。

# MCP 接入指南（外部 MCP 客户端接 vrp）

> 本文是**外部 MCP 客户端接入指南**：Claude Code / Claude Desktop / 任意 MCP 宿主
> 如何把 vrp 的 11 件工具（含 `vrp_query` 22 查询类型）挂进会话。
> vrp 是 stdio 产者侧——零服务端红线不动（vrp 不起端口、不做托管，客户端进程拉起即用）。
> AI 生产方（写事务/梳理工件）另读《契约/》与 `skills/vrp-loop` + `skills/vrp-curation`。

## 产链两步

```bash
# 1. 装 vrp（仓根可编辑安装；MCP SDK 为可选依赖）
pip install -e ".[mcp]"        # 仓根执行；mcp>=2.0,<3（实测 2.3.0）

# 2. 全链出 facts.db（MCP 是 facts.db 的消费面，先有库后有查询）
vrp run <repo>                  # S0→S1→ETL→xcheck
```

启动：`vrp mcp <repo>`（stdio 传输；一个 server 绑定一个 repo）。
交互终端手跑会向 stderr 提示等待 MCP 协议帧（stdout 是协议信道，一个杂字节都会毁帧）。

## 客户端配置

### Claude Code

```bash
claude mcp add vrp -- vrp mcp D:\path\to\repo
```

`Scripts` 不在 PATH 时用 python -m 形态（等价，所有宿主通用）：

```bash
claude mcp add vrp -- python -m vrp.cli mcp D:\path\to\repo
```

### Claude Desktop（Windows）

编辑 `%APPDATA%\Claude\claude_desktop_config.json`：

```json
{
  "mcpServers": {
    "vrp": {
      "command": "vrp",
      "args": ["mcp", "D:\\path\\to\\repo"]
    }
  }
}
```

保存后重启 Claude Desktop；工具出现在会话的 MCP 工具列表（server 名 `vrp`）。

### 任意 MCP 宿主

vrp 只实现标准 stdio 传输：宿主以子进程拉起 `vrp mcp <repo>`（或
`python -m vrp.cli mcp <repo>`）即可完成 initialize/tools 列举/调用握手。

### 多仓

一个 server 绑定一个 repo——多仓各注册一条（名字区分：`vrp-仓A` / `vrp-仓B`）。

## 工具清单（11 件）

| 工具 | 面 | 一句话 |
|---|---|---|
| `vrp_query` | 读 | 22 查询类型单强工具（见下表）；`target` 载主键，`options_json` 载次级参数 |
| `dossier` | 读+写产物 | S5 任务型接料简报（T1-T4 预算档；默认跳外部工具快速确定） |
| `curate_submit` | 写（.vrp） | 提交 AI 梳理工件（slices/structure）确定性校验+入库；拒收回执带稳定错误码 |
| `curate_reject` | 写（.vrp） | 用户否决已入库工件（保守方向动作） |
| `curate_refresh` | 写（.vrp） | 死 fid 确定性重映射（内容漂移/项目改名都走 fid_ledger 稳定 qn 键桥接） |
| `tx_preview` | 读 | 事务预演 diff（无闸门不动树）；提交前自审 |
| `tx_submit` | 写（.vrp） | 事务持久化到 `.vrp/transactions/`（严格 schema，不执行） |
| `tx_run` | 写（树） | 执行事务过闸门（G0-G5）出 verdict；**T4 恒 needs_confirmation** |
| `render` | 读+写产物 | 简报面（verdicts/slice）或 S8 全静态报告族（report.html/tour/IR/SARIF） |
| `session` | 读+写 | 信任模式生命周期（begin/end/report；单仓单活跃会话） |
| `enforce` | 写（findings） | S7 架构执法：入库 structure 过 import-linter，违约=P9 findings |

## vrp_query 22 查询类型

| query_type | target | options_json | 说明 |
|---|---|---|---|
| `search` | 查询文本 | `limit` | AI 入口：名/全名匹配，精确先行，回 fid 句柄供下钻 |
| `architecture` | — | — | L0 全局图（优先吃已入库 structure） |
| `module` | file_path | `limit` | L1 文件下钻 |
| `symbol` | fid | — | L2 符号下钻：签名/行号/callers/callees/findings |
| `facts` | SQL | `params`, `max_rows` | 轻量只读 SQL（单条 SELECT/WITH；schema 见 `vrp/schema/facts_schema.sql`） |
| `callers` / `callees` | fid | `limit`, `offset` | 全量邻居表（非测试方优先排序 #378）；`truncated=true` 即 offset+limit 翻页 |
| `slice` | slice_id | — | 业务线视图 |
| `path` | `from_fid->to_fid` | `max_hops`（≤10） | 沿边最短耦合路径（逐跳类型/证据/置信度） |
| `seams` | — | — | 跨模块边聚合（无 structure 诚实报 missing） |
| `coverage` | — | `paths`, `kinds` | 索引完备性；无 paths=缺口盘点 |
| `impact` | — | `base`, `paths`, `depth`, `direction`, `tests` | 变更爆炸半径+建议测试（只读） |
| `drift` | — | — | 工件漂移统一查询（fresh/missing_*/remap 候选） |
| `curate_slices` | — | — | 已入库业务线清单（含状态） |
| `curate_structure` | — | — | 读已入库总体 structure |
| `curate_receipt` | — | — | 读最近一次 CLI 梳理回执 |
| `tx_verdicts` | tid（空=全列） | — | 事务 verdict 记录 |
| `sinks` | — | `limit` | 安全 sink 候选按结构重要性排序（入口可达先行，再按严重度）；**空=先跑 `vrp s2`** |
| `taint_candidates` | — | `limit` | 入口可达 sink 候选（带 entry_chain 最短 BFS 链） |
| `runtime_logs` | — | — | B6 运行时日志对账面：module×level 四象限（both/dynamic_only/static_quiet/quiet）+模块明细；**空面=先跑 `vrp logs` 导入** |
| `crosswise` | — | — | B6-4' 四方对账聚合读面：logs 四象限+edges×runtime_calls 三分类+findings×案卷索引邻域 join；案卷先经 CLI `vrp crosswise --cases` 导入 |
| `testdebt` | — | `limit`, `weights` | X24 测试债排序读面（GMH/review agent 消费场景）：untested 代码×风险开放公式排序；`weights` 载 `{"chg": 1.0, "cc": 0.5, "deg": 0.5, "span": 0.25}` 覆盖（未知键拒绝）；覆盖快照新鲜度提示见设计稿-X24 精化三处 |

## 典型回路

- **探索**：`search` 拿 fid → `symbol`/`callers`/`callees` 下钻 → `path`/`seams` 看耦合。
- **梳理**：`dossier`（T1-T4 接料）→ `curate_submit`（slices/structure）→ 拒收按回执错误码修后重提。
- **事务**：`tx_preview` 自审 diff → `tx_submit`（大重构拆序列走 CLI `transact-batch`）→
  `tx_run` 过闸门；**T4 发布只走人工 CLI `vrp transact --confirm`，agent 不代发**。
- **安全审查**：先 `vrp s2`（sinks/taint_candidates 的数据源）→ `sinks` 排序面 →
  `taint_candidates` 拿可达链。

## 预算与诚实边界

- **预算**（`vrp/mcp_budget.py`）：工具内联输出 ≤24K 字符（~24K 以上宿主会把结果外置
  成文件重引入读写成本，AA2 实录）；超帽做 **JSON 感知确定性收缩**而非砍字节——最长列表
  对半截（保头部）→最长字符串截头（`...[truncated]` 尾）→整体信封兜底，截断永远可见
  （`_truncated` 备注）。自由文本输入 ≤10K；JSON 载荷（sql/payload_json/tx_json/
  options_json）≤1 MiB。行数限额可经 `VRP_TOOL_RESULT_LIMITS`（JSON）覆盖；
  `VRP_OUTPUT_FORMAT=gcf` 切 GCF 紧凑编码（超帽回退 JSON 收缩链）。
- **诚实空集**：`sinks`/`taint_candidates` 空=EE1 secscan 未跑（先 `vrp s2`），不是"无风险"。
- **新鲜度**：facts.db 陈旧时 `dossier` 拒跑（M4 新鲜度闸门）——先 `vrp run`。
- **读/写分账**：`vrp_query` 纯只读；写工具只落 `.vrp/`（事务与产物），动树的只有 `tx_run`
  （闸门内）与 `session`/`enforce`（findings 面）；vrp 不替你调任何外部服务。
- **会话**：单仓同时只允许一个活跃信任会话。

# VRP — 证据驱动的代码仓库重构治理管道

<p align="center"><img src="logo.svg" width="128" alt="VRP logo"></p>

![version](https://img.shields.io/badge/version-0.3.0-f08a4b)
![python](https://img.shields.io/badge/python-3.11%2B-blue)
![deps](https://img.shields.io/badge/dependencies-stdlib%20only-2ea44f)
![tests](https://img.shields.io/badge/tests-4550%20green-2ea44f)
![license](https://img.shields.io/badge/license-0BSD-informational)

> 把 AI 快速堆出来的仓库，变成**有事实基础、可验证、可执行重构**的对象。

**产品页**：<https://ah23333.github.io/VRP/>

AI 辅助开发让代码产出的速度远超人工审查能消化的速度。当代码库主要由 agent 生成、又主要由 agent 维护时，「凭感觉重构」不再可接受——每一次移动、删除、改写都需要证据支撑，每一次落地都需要可回滚的边界。VRP 把一个仓库变成一张规范化的事实网络（`facts.db`），在其上提供病理检测、信息装配、重构事务与架构执法：所有结论可溯源，所有变更可验证，所有过程可审计。

**为谁服务**

- **主用户：通用 AI agent**（不绑定特定框架）——消费 facts.db 与 MCP 十一件工具；产物是文件与数据库，不是服务
- **辅用户：vibe 开发者（人类）**——消费 report / dossier 等人读产物：理解项目、判断梳理意见、做出决定

**设计原则（三红线）**

1. 静态产物、无服务端、无前端构建链；同一 facts.db → 字节级相同产物
2. 纯 Python 标准库（≥3.11），零第三方运行时依赖；外部工具全部子进程化、可审计可重放
3. 诚实优先：外部信号缺失或超时一律如实降级（skipped / 诚实记录），不伪造结果

<!-- doclint {"id": "readme-quick-count", "claim": "快速层 (\\d+) 例", "source": {"kind": "pytest-collect", "component": "quick"}} -->
<!-- doclint {"id": "readme-deep-count", "claim": "深度层 (\\d+) 例", "source": {"kind": "pytest-collect", "component": "deep"}} -->
<!-- doclint {"id": "readme-total-count", "claim": "全量 (\\d+) 例", "source": {"kind": "pytest-collect", "component": "total"}} -->
<!-- doclint {"id": "readme-astgrep-rules", "claim": "ast-grep (\\d+) 规则", "source": {"kind": "glob", "pattern": "vrp/rules/s2/*.yml"}} -->

## 管道一览

```
S0 precheck ─→ S1 CBM 索引 ─→ S1.5 ETL(facts.db) ─→ xcheck 交叉验证
                     │
                     ├─→ S2 病理检测（ast-grep/内置 sink 登记表/死代码/变异三引擎/P4·P2 补位）
                     ├─→ S3 校验器组（锚定/覆盖率/证据闸门）
                     ├─→ S4 freeze（基线快照 + 变更预筛）
                     ├─→ S5 dossier（五视图装配 + repomap + 任务型预算）
                     ├─→ S6 重构事务（G1-G5 闸门 + git 原子提交/回滚）
                     ├─→ S7 enforce（架构执法：21 引擎违例 → P9 findings）
                     └─→ S8 report（archify 报告 + SARIF/Mermaid 降级链）
```

核心产物：`<repo>/.vrp/facts.db`（规范化事实层与注解宿主）与 `dossier.json`（信息装配）；重构事务在其上声明、验证、执行。

## 核心概念

| 概念 | 说明 |
|---|---|
| facts.db | 规范化事实层——符号/边/病理/verdict 的唯一事实源；CBM 索引经五级证据路由 ETL 而来（文件粒度增量） |
| fid | 符号身份（sha256）——文件字节不变则 fid 不变；`fid_ledger` 记录身份史，是 drift 重定位的锚 |
| dossier | 五视图信息装配（T1-T4 任务型预算）——agent 开工前的领地地图 |
| curate 工件 | AI 对仓库的理解以可验证数据入库：slices（业务线）+ structure（模块+层 DAG+规则）；全验过才入库，否决留痕 |
| 重构事务 | 声明式 tx.json 过 G0-G6 闸门——git 原子提交或整体回滚；T4（内容微调）永不自动放闸 |
| verdict | 事务裁决（PASS/FAIL/needs_confirmation）——open 项自动回馈进 dossier evidence |
| drift | 事务落地后工件失锚——drift 诊断 / remap 半自动恢复 / curate-refresh 库内直刷 / refresh 一键闭环 |
| P 码 | 病理类型码（P4 死代码/P5 危险 API/P9 架构违例等）；S6 开放评分公式排序，分量明细人可手算复验 |

## 安装

```powershell
pip install -e .                       # 纯标准库，无第三方依赖
```

- **CBM 缓存零配置**：默认落 `<repo>/.vrp/cache`（per-repo 隔离）；`CBM_CACHE_DIR` 可选覆盖；`vrp gc` 审计/清理
- **零安装试用**：`python -m vrp.build_pyz` 构建单文件 `dist/vrp.pyz`，`python vrp.pyz --help` 即用
- **工具沙箱**：`python bootstrap.py` 一条命令重建 `work/`（外部工具全部钉版本收录，幂等）；前置：Python ≥3.11、Node.js + npm、git、[CBM](https://github.com/DeusData/codebase-memory-mcp/releases)

## 快速开始

repo 参数绝对/相对路径皆可（相对=当前终端目录），省略时默认当前目录。

```powershell
vrp run <repo>                          # S0→S1→ETL→xcheck 全管道（首次必跑；缺省每阶段一行摘要，--verbose 全量 JSON）
vrp status <repo>                       # facts.db 新鲜度快照
vrp s2 <repo>                           # 病理检测（findings + 差异登记簿）
vrp findings <repo>                     # S6 开放评分公式排序的病理清单
vrp dossier <repo> --task T1            # 五视图装配（T1-T4 任务型预算）
vrp curate <repo>                       # AI 梳理工件验收入库（.vrp/ai/ slices/structure）
vrp transact <repo> tx.json --preview   # 重构事务 diff 预览（无闸门不改树）
vrp transact <repo> tx.json             # 重构事务（声明→闸门→原子提交或回滚）
vrp verdicts <repo>                     # verdict 历史（open 项自动回馈进 dossier evidence；--lint=M17 存档跨机可移植性检查）
vrp report <repo>                       # 人类产物：.vrp/report/ 静态报告
vrp mcp <repo>                          # AI 接口：MCP server over stdio（十一件工具）
```

## CLI 命令（81 子命令，按场景分组）

`vrp --help` 全列；`vrp <cmd> --help` 参数详情；多数命令支持 `--json` 机器读。设计动机与实施记录见《交接文档.md》对应条目。

### 管道主线

| 命令 | 用途 |
|---|---|
| `run` | 全管道一发 S0→S1→ETL→xcheck；`--watch` 变更自动重跑（防抖+增量，Ctrl+C 干净退出）；`--reindex` 强制重索引 |
| `precheck` | git 快照 / 语言普查 / 命令发现 |
| `index` / `status` | CBM 索引（缓存默认 `<repo>/.vrp/cache`）/ 状态查询 |
| `etl` | CBM → facts.db 五级证据路由；文件粒度增量默认自动，`--full` 强制全量；schema 迁移链见《契约/schema版本承诺.md》 |
| `etl-health` | ETL 健康面：fid 唯一/六向零孤儿/去重等不变式检测+修复建议（只检测不自愈；rc 0 健康/1 违例） |
| `xcheck` | code-atlas 四元组交叉验证 → 差异登记簿 |
| `xcheck-explain` | xcheck 差异解释（现象→原因→修法） |
| `s2` | 病理检测六引擎并发：ast-grep 15 规则（9 基础+6 危险 API 族）+ 内置 sink 登记表（零依赖 9 规则+入口可达性标注）+ bandit 外部 SAST 引擎（可选；pip 装/VRP_BANDIT_BIN/缺失优雅降级 skipped——覆盖 B1xx 断言/B3xx 弱 hash/B4xx 黑名单导入等内置登记表不覆盖的规则族）+ 死代码（三级置信度）+ knip/vulture + jscpd；`--exclude` 排除 glob（可重复，gitignore 子集语义）裁掉非信号面（生成文档/vendored 等），激活时结果带 excluded/skipped_exclude 审计计数 |
| `freeze` | 基线命令执行 + graph 快照 + 变更预筛 |
| `dossier` | 五视图装配（架构/简报/repomap/证据/摘要；T1-T4 任务型预算） |
| `report` | 静态报告 `.vrp/report/`：archify 渲染 + chain 多页互链 + fusion 六风格总览 + tour 新人导览 + SARIF（缺工具降级 Mermaid） |
| `brief` | 高管一页纸（T12）：技术债量化+密度、风险集中度 top 文件、治理在册、趋势箭头（首跑定基线，复跑出 rising/falling/flat；快照 append 进 runtime_evidence） |
| `session` | 全信任模式：begin/end facts.db 快照 + 初末计数 diff + verdict 时间线 |

### 梳理与执法

| 命令 | 用途 |
|---|---|
| `curate` | AI 梳理工件验收入库（全验过才入；`--reject` 否决留痕；复验失效标 stale） |
| `curate-auto` | 内置 LLM 梳理循环（配 OpenAI-compatible key；自动六步；全留痕、key 不落盘） |
| `curate-merge` | 两代理梳理产物三方合并（base/ours/theirs；冲突留痕保 ours、零静默丢；rc=1 待裁决） |
| `curate-refresh` | fid 重映射库内直刷（drift 恢复写路径；全量重验才入库；同步治愈 `.vrp/ai` 声明文件） |
| `drift` | 梳理工件漂移查询（fid_ledger 反查重定位候选；`--history N` 漂移历史；有漂移 rc=1） |
| `remap` | 漂移恢复半自动：唯一候选一键写回 `.vrp/ai/*.json`；多/无候选诚实 unresolved |
| `refresh` | 漂移恢复一键环：S0→S1→ETL→xcheck→drift→remap→curate→report |
| `enforce` | S7 架构执法：structure 层 DAG+rules → 按语言路由 21 引擎（py/ts/go/rs/java/cs/kt/c/php/scala/rb/dart/swift/zig/lua/objc/pl/erl/r/clj/ml 等）→ P9 findings；混仓分治（逐语言只插不删+跨语言边上报） |
| `seams` | 模块间跨界边聚合（strangler 重建顺序原料） |
| `propose` | 重组切片提议：确定性分区草案 → `.vrp/proposals/` |
| `scaffold` | strangler scaffold：模块骨架 + re-export shim 模板 + 迁移序（先边缘后核心） |
| `migprog` | 迁移进度追踪（跨界边收缩%；`--snapshot` 落审计流） |
| `tour` | 新人模块导览（职责一句话+由浅入深阅读序+锚点；`--html` 静态页） |

### 重构事务

| 命令 | 用途 |
|---|---|
| `transact` / `transact-batch` | 事务执行（`--preview` diff 预览不改树）/ 目录批处理 |
| `verdicts` | verdict 历史查询（`--tid` 单条；`--lint` M17 存档交换可移植性检查——schema/文件名/时间戳/机器本地路径四类守卫，命中 rc=1；open 项自动入 dossier evidence） |
| `fixpropose` | 单 finding → LLM 产事务草案（草案永不执行——执行只走 transact 闸门；不可修诚实转义） |
| `validate` / `gate` | 锚定+覆盖率校验 / AI claim 证据闸门 |

### 病理与分析

| 命令 | 用途 |
|---|---|
| `assess` | 迁移前评估（引擎能力矩阵+风险提示；纯只读） |
| `graph` | 调用图网络指标：PageRank + LPA 社区 + structure 模块对账（图论社区 vs AI 梳理交叉验证） |
| `xrepo` | 跨仓联邦查询（G18）：多 facts.db 只读关联——per-repo 概览+跨仓名字交集（服务边界候选）+`--manifest` 服务清单声明跨仓边；跨仓调用不索引，shared names 是候选非确认引用；rc 恒 0 |
| `findings` | 病理清单（S6 开放评分排序；`--dismiss` 反馈降权——只调序不删除） |
| `score` | finding 评分：分量明细人可手算复验；`--weights` 可覆盖 |
| `testdebt` | 测试债排序（X24）：untested 代码×风险开放公式（chg/cc/deg/span 分量可手算；测试文件/minified 资产/构建配置/linked/covered 排除、measured-untested 强信号、undetermined 诚实不入排；`--weights` 可覆盖；rc 恒 0） |
| `groups` | 同根因聚合（Sentry fingerprint 语义；归组不删行） |
| `complexity` | 圈复杂度+认知复杂度（py/ts 先行；MI/Halstead 诚实不做） |
| `analyze` | 终端原生 AI 分析：单轮 LLM 结构化报告（材料=dossier T1+findings top 20 确定性派生；facts 陈旧自动重建；落 `.vrp/analysis.md`，审计 `.vrp/analyze/`） |
| `chat` | 终端原生 AI 问答 REPL（dossier T1 简报注入；斜杠命令 /quit /dossier /findings /refresh /clear；`--log` 才留会话日志） |
| `shell` | facts.db 人肉探索 REPL（Y24）：code.interact + 预置查询模板 tables/schema/q/sym/callers/callees/slices/structure；只读连接；非 TTY 诚实退出 rc=1（脚本化走 `mcp`） |
| `notebook` | 静态 .ipynb 导出（Y25）：预置查询单元（表概览/符号查找/枢纽/切片/结构/findings 概览）；确定性字节、仓相对路径（`--out` 改道，缺省 `.vrp/notebook.ipynb`） |
| `cochange` | git 共现隐式耦合边（support/confidence 开放公式；CALLS 显式依赖的对照面） |
| `timeline` | 架构腐化时间线：git 采样回放+步间度量+转折点叙事（"这个仓库哪天开始烂的"） |
| `layermetrics` | 层度量：fan-in/out、instability、可选阈值违例（rc=1 CI 可用） |
| `profile` | 仓库数字画像：Gini/集中度/边密度/枢纽 top5 |
| `pitindex` | 坑→测试防复发索引（GAP 缺口 / DRIFT 失锚分开呈现） |
| `dossier-diff` | 两份 dossier 对账（新增/消除/变化清单；release notes 素材） |

### 证据与审计

| 命令 | 用途 |
|---|---|
| `traces` | 运行时调用证据导入（runtime_calls 独立表；agreed/observed_only/static_only 对账） |
| `logs` | 运行时日志证据导入（runtime_logs 独立表；中立格式 {events:[{ts,kind,module,level,template,attrs}]}，模板化外部化；module×level×静态 findings 四象限对账 both/dynamic_only/static_quiet） |
| `crosswise` | 四方对账只读聚合（B6-4'：logs 四象限+edges×runtime_calls 三分类+findings×外部案卷索引 file+line 邻域 join ±3 行；--cases 中立格式 per-label 幂等；unmatched 案=静态 recall 诚实测量） |
| `coverage` | 索引完备性核验（引用图文件前先核验；六态+建议） |
| `impact` | 变更影响面 BFS+建议测试（suggested ≠ sufficient） |
| `testcov` | 静态关联 vs 实际行覆盖对账（「静态说有测试但从不执行」假关联现形） |
| `golden` | Golden 审计矩阵：committed 真值双面审计（violations 多集匹配+symbols 五键；禁止导出与自己比） |
| `mdcode` | Markdown 代码块 vs facts 符号比对（doc-only/kind-mismatch 漂移候选） |
| `argcheck` | 参数级对账：too_few/too_many/unknown_kwarg（签名字符串为唯一基准） |
| `sweep` | 阈值敏感度扫描（离线重切 payload；悬崖点选阈值） |
| `review` | SARIF → PR review comments 载荷（本地转换零服务端） |

### 治理与工程

| 命令 | 用途 |
|---|---|
| `doclint` | 活文档防漂移：markdown 内数字断言对真值源对账——文档说谎检测器（本 README 顶部四个标记即活例） |
| `doctor` | 工具链自诊断（core 缺失 rc=1；engine 缺失只报能力降级） |
| `explain` | 错误码速查（gate/curate/P 三族） |
| `perf` | 性能回归追踪（run 四阶段自动计时；相对+绝对双门旗标） |
| `relnotes` | release notes 半自动（commit × 交接交叉核对；实时核码不信快照） |
| `smoke` | 跨仓冒烟一键化（verify/ 逐仓全链；rc=1 on FAIL） |
| `gc` | CBM 缓存 GC（审计→dry-run→真删三段式） |
| `flakes` | flake 登记表（只记录不掩盖；validate 漂移守卫） |
| `langmatrix` | 语言能力矩阵（每格实时核码生成，零硬编码） |
| `secrets` | 密钥扫描（worktree+`--history` blob 遍历；命中 rc=1 CI 可用） |
| `sbom` | SBOM+离线漏洞对账（H2）：四清单提取（requirements*.txt/pyproject/package.json+lock/go.mod）→CycloneDX 1.5 确定性生成；`--osv` 用户自备 OSV JSON（文件/数组/osv.dev 导出目录）纯离线匹配——零内置库零网络；命中 rc=1；range-only 依赖诚实列 version-unresolved 不猜 |
| `repair` | facts.db 损坏诊断+指导性重建（L13）：诊断序列（openable→integrity_check→schema 对账→逐表 count 损坏定位→meta 核查），rc 0=healthy 1=有问题；`--rebuild` 执行臂=备份（`\<ts\>.bak` 留档取证）→OWNED_TABLES 容损抢救（逐表 DatabaseError 计损，unsalvageable 诚实点名）→full ETL 重建（公共路径）→回植+二遍复验；repair=诊断+指导重建，不修数据 |
| `mutate-plan` / `mutate-run` | 变异预算采样 / 变异执行（mutmut·Stryker·cargo-mutants） |
| `config` | LLM API 配置向导（OpenAI-compatible；交互三问写 `.vrp/config.json`，key 默认走环境变量不落盘；`--show` 掩码回显 / `--test` 连通性 ping / `--store-key` 明文存储） |
| `docs` | 捆绑文档本地浏览（U14）：docs/ 随 wheel 分发（package-dir 映射 `vrp.docs`→`docs/`）；缺省列全量清单，`vrp docs <路径或唯一文件名>` 读单篇；零网络只读；`--json` 机读面 |
| `completion` | shell 补全脚本生成（bash/zsh/pwsh 三靶；argparse 单源内省静态生成，补全时零运行时回调；输出确定性字节一致） |
| `visualcheck` | 渲染层回归验收（GG3）：标准报告四面（report/fusion/tour/chain）自动发现→headless Edge 逐视口截图（VRP_EDGE_BIN 覆写，缺浏览器诚实 skip rc=1）→PNG+visualcheck.json 确定性清单（sha256 键、零时间戳）；`--base` 基线 sha256 对比（identical/diff/new/gone 四分类，rc 1 on diff）；同内容字节稳定已探针实证 |

## AI 接口（MCP，十一件工具）

`vrp mcp <repo>`：MCP server over stdio（per-repo 绑定；`pip install -e ".[mcp]"`）。十一件：

| 工具 | 用途 |
|---|---|
| `vrp_query` | 单强查询工具，22 类型：search/architecture/module/symbol/facts/callers/callees/slice/path/seams/coverage/impact/drift/curate_slices/curate_structure/curate_receipt/tx_verdicts/sinks/taint_candidates/runtime_logs/crosswise/testdebt（options_json 载次级参数；sinks/taint_candidates=EE5 安全候选消费面，`vrp s2` 先跑否则诚实空集；runtime_logs=B6 运行时日志对账面，`vrp logs` 先导否则诚实空面；crosswise=B6-4' 四方对账聚合读面；testdebt=X24 测试债排序读面，X24 D6 兑现——CLI 十四批消费验证后 MCP 加面） |
| `dossier` | S5 开工简报（T1-T4 任务型预算） |
| `curate_submit` | 梳理工件提交验收入库（kind=slices/structure） |
| `curate_reject` | 用户否决留痕（agent 可转达） |
| `curate_refresh` | 确定性 fid 重映射（与 CLI 同权） |
| `tx_preview` | 事务 diff 预览 |
| `tx_submit` | 事务提交执行 |
| `tx_run` | 事务执行（T4 返回 needs_confirmation——永不自动放闸） |
| `render` | 渲染（kind=verdicts/slice/report） |
| `session` | 全信任模式（action=begin/end/report） |
| `enforce` | S7 架构执法（P9 findings） |

- **isError 面归零**：内部错误统一 `{"error"}` 成功形状，不裸崩
- **五层输出预算**：24K 硬顶+JSON 感知确定性收缩；静态限额表+`VRP_TOOL_RESULT_LIMITS` env 覆盖；SQL 超时 progress_handler；输入上界 1MiB/10K
- **`VRP_OUTPUT_FORMAT=gcf`** 可选紧凑编码（语义键声明一次；混合形状诚实回退 JSON）

## 场景 skill

`skills/` 目录四个场景操作协议（SKILL.md；agent 接 vrp MCP/CLI 后的消费指南；形状守卫 tests/test_skills.py）：

| Skill | 场景 | 说明 |
|---|---|---|
| `vrp-loop` | 重构 | 八步事务循环（定位→下钻→产出→预览→执行→verdict→修复→回归）；T4 不放闸、每事务至多 3 重试 |
| `vrp-curation` | 梳理 | slices/structure 六步生产线（验证入库+drift remap）；拒收码速查 |
| `vrp-archaeology` | 考古 | 读懂陌生/遗留仓：事实层→dossier→timeline→cochange→病理→report（只读零写） |
| `vrp-review` | 审查 | 证据化审查：findings→xcheck→impact→testcov→review 评语；advisory 非 gate |

## 重构事务与闸门

事务失败即整体回滚（git 原子性），verdict 落 `.vrp/verdicts/`：

| 闸门 | 检查 | 稳定规则码 |
|---|---|---|
| G0 | apply 前置校验 | `gate/G0/apply-edits` |
| G1 | 提交后重索引（旁路 ETL） | `gate/G1/parse-errors` |
| G2 | lint/typecheck | `gate/G2/static-check` |
| G3 | 测试套件 | `gate/G3/test` |
| G4 | 声明等价：**五信号**——符号集/使用边/悬垂引用/verify_changes/**difftastic 结构 diff**（同符号体内偷改可抓） | `undeclared-change` `edge-mismatch` `dangling-reference` `verify-broken` `structural-change` |
| G5 | 死代码单调性 | `gate/G5/dead-code-increase` |
| G6 | git 提交失败→回滚树+诚实 aborted 裁决（提交先于记账：绝不留 DB=committed 却无 git 提交的假象） | `gate/G6/commit-failed` |

外部信号缺失/超时一律诚实降级（skipped / 诚实记录），不伪造结果。

## 测试

```powershell
python -m pytest -q                        # 快速层 3021 例 ~4-8min（默认排除 deep）
python -m pytest -m deep -q                # 深度层 1529 例 ~15-30min（真实工具全外链 E2E）
python -m pytest -m "deep or not deep" -q  # 全量 4550 例（阶段性完工验收）
```

深度层含：双仓基准、序贯事务 E2E、闸门假阳性性质、fuzz、字节级复现、三语言变异执行 E2E。

## 文档（docs/）

阅读路径与状态分类见《docs/README.md》；逐篇一句话定位如下（设计动机/实施记录见《交接文档.md》对应条目）。

**docs/ 根（接手即读）**

- 《产品目标.md》——定位与成功判据
- 《交接文档.md》——环境/基准数字/代码地图/批史（append-only）
- 《踩坑历史.md》——实测坑与纪律（pitindex 防复发索引数据源）
- 《glossary.md》——术语表（fid/remap/drift/verdict/OWNED_TABLES 等）
- 《理论出处.md》——概念↔经典书/论文映射

**契约/**——AI 生产方必读

- 《契约/事务契约.md》——事务 schema/G 码对照/生产指南
- 《契约/梳理工件契约.md》——slices/structure schema 唯一权威
- 《契约/schema版本承诺.md》——facts.db schema 版本政策与迁移链

**构想/**——定稿与候选池

- 《构想v6-核验后S1-S5定稿.md》——S1-S5 定稿（历史）
- 《构想v7-AI梳理层与S7-S8定稿.md》——主流程当前权威
- 《构想v9-融合报告形态.md》——展示层定稿候选（原型待拍板）
- 《构想v10-拓展性候选与轮子调研.md》——候选清单 I（18 项）
- 《构想v11-拓展性候选与轮子调研II.md》——候选清单 II（25 项）
- 《构想v12-拓展性候选与轮子调研III.md》——候选清单 III（28 项）
- 《构想v13-参照调研优化候选.md》——参照调研提炼（11 项，AA/BB/CC 系列）
- 《构想v14-安全面扩展规划.md》——漏洞检查方向规划（EE 系 6 项；EE1/EE2 已立项触发即燃，EE3-EE6 触发驱动）
- 《构想v16-渲染层效果面候选.md》——archify v3.3.4 效果面五轮学习固化（GG 系 7 项；样例档案 work/archify_samples/ 85 件 gitignored）
- 《构想v17-发版后发散候选.md》——发版后发散：运行环境与工作流面（HH 系 7 项；HH1 触发即燃，HH2-HH7 触发驱动；素材=#355 发版批+#356 五仓战役实录）

**设计稿/**——立项→实施锚点

- 《设计稿-AA1AA2-MCP消费面改造.md》——已实施
- 《设计稿-B4-测试覆盖对账.md》——已实施
- 《设计稿-F15BB3-查准查全基准与Golden审计矩阵.md》——已实施
- 《设计稿-BB1V17-调用边置信度分层与schema迁移矩阵.md》——已实施
- 《设计稿-C9-修复提案闭环.md》——已实施
- 《设计稿-B6-GMH双向集成.md》——已收尾（砍尾裁决 D7：砍 B6-3/B6-4 GMH 侧/采集器 bug 三件，零技术损失；GMH 消费形态见《MCP接入指南.md》）
- 《设计稿-X22-超大仓分片索引.md》——已实施（归因三件套：xcheck 段内计时二分+ETL `--exclude` 穿线 run/etl 两面+`vrp etl-health` 体积归因小节；X22 分片本体 defer——重访条件收紧为"单库写/查瓶颈实证"）
- 《设计稿-X24-测试债排序.md》——已实施（`vrp testdebt`：untested 代码×风险开放公式；测试文件/minified 资产/构建配置/linked/covered 排除、measured-untested 强信号、undetermined 诚实不入排；MCP 面已兑现 #374——`vrp_query` 第 22 型 testdebt）
- 《设计稿-A1-架构腐化时间线.md》——已实施
- 《设计稿-C7-混仓分治执法.md》——已实施
- 《设计稿-J8-ETL增量化.md》——已实施
- 《设计稿-J9-S2病理引擎并行.md》——已实施
- 《设计稿-M16-curate工件三方合并.md》——已实施
- 《设计稿-R2-co-change隐式耦合边.md》——已实施
- 《渲染层方案.md》——已被《构想v7》取代（S8 交付层头脑风暴定稿，保留作决策过程记录）

**调研/**

- 《参照调研-codegraph双仓.md》——codegraph 双仓学习报告
- 《优先级总表-44项重排.md》——剩余 44 项排期定稿（排期≠批准）
- 《跨项目实测报告-2026-11-10.md》——15 个本机项目全链实测

**评估/**

- 《A-B评估协议-防侧信道.md》——A/B 评估方法论（防侧信道）
- 《SARIF-CI消费指南.md》——外部 CI 消费 vrp SARIF 指南
- 《MCP接入指南.md》——外部 MCP 客户端（Claude Code/Claude Desktop/任意 stdio 宿主）接 vrp 11 工具/`vrp_query` 22 查询类型指南
- 《MCP可用性题集.md》——LLM 工具使用验收 10 题（`python -m vrp.mcp_eval prepare|check`）；CC3 安全面 9 题（`python -m vrp.mcp_eval_cc3 prepare|check`，EE5 sinks/taint_candidates 消费面）
- 《跨仓采集实测记录.md》——`vrp traces`/`crosswise`/采集器全链跨仓实测长期台账（已测仓总览/qn 普适性/可扩展性数据点/清理台账；append-only）

**治理/**

- 《Checklist-并发归并确定性.md》——新并行代码点必过审查项
- 《vendored-上游跟踪规范.md》——外部组件上游跟踪 SOP
- 《第三方许可登记.md》——license 全清单+兼容性结论
- 《致谢与轮子来源.md》——致谢+轮子学习方法论
- 《竞品对照矩阵.md》——与 SonarQube/CodeScene 等定位对照

## 外部工具（可选，缺失则降级）

CBM（索引）、code-atlas（交叉验证/MCP）、ast-grep、mutmut 2.4.5 / Stryker 10.1.1 / cargo-mutants（变异）、difftastic 0.72.0（结构 diff）、knip / vulture / jscpd、repomix（rawpack）、[archify](https://github.com/tt-a1i/archify) v3.3.5（S8 渲染，vendored）。二进制沙箱化于 `work/`，路径可用环境变量覆盖（`VRP_*_BIN` 等）。

- 重型子进程默认低 CPU 优先级（不抢交互前台；`VRP_CHILD_PRIORITY=normal` 恢复）
- Stryker worker 孤儿进程自动收割（Windows）

## 发布

开发与测试全在本地完成；GitHub（`AH23333/VRP`）仅作 push 与 release 目标，**不做 CI/Actions**。

- **本地门禁**：`.githooks/pre-push`（`git config core.hooksPath .githooks` 激活）——推送前快速层 3021 例全绿才放行（~4-8min，慢环境留足超时）；跳过用 `git push --no-verify`
- **版本**：当前开发版本 **0.3.0**；最新 GitHub release **v0.3.0**（2026-12-08，Latest：测试债排序 testdebt+X22 归因三件套——xcheck 计时二分/ETL --exclude/etl-health 体积归因+逐构件深挖修复系 #283-#335+dogfood gitignore-scope 收官+archify v3.3.4 升级+渲染层 LEDGER/KILN 重做，82 commits 自 v0.2.0；v0.2.0 release 同日回补），发布走 GitHub release API 打 tag

## 平台

主开发环境 Windows + PowerShell 5.1；Python ≥3.11；产物尽可能落 D 盘。

## License

本仓原始代码以 **0BSD** 发布（根目录 `LICENSE`）；vendored 组件（archify/pele MIT、JetBrains Mono OFL、ECharts Apache-2.0）保留各自许可，声明随 wheel `dist-info/licenses/` 分发——全清单见《第三方许可登记.md》。

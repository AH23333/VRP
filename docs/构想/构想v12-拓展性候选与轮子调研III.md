# 构想v12 — 拓展性候选与轮子调研 III

> 状态：发散清单（未立项）。与《构想v10》（A-G 十八项）/《构想v11》（H-Q 二十五项）正交的第三批维度（R-Z 九组 28 项）。
> 方法论同前两批：**先找轮子再决定造/学/绕**；轮子名单只收确认存在的工具（宁缺勿错）。
> 优先级直觉：亮点=R1/S7/R2（原创组合与治理闭环）；甜点=小时级成本；硬核=需设计稿。

## R. 分析科学面（facts.db 的科学视角）

### R1. 网络科学指标
- **是什么**：调用图作为网络——PageRank 找核心节点、LPA 标签传播社区检测、k-core 分解；**LPA 社区与 propose 聚类对账**（AI 提的模块 vs 图论社区，分歧即发现）。
- **轮子**：**networkx**（算法参考——PageRank 幂迭代/LPA 标签传播；环境有 3.6.1 但运行时零依赖红线→自实现简化版；v9 手写 FR 迭代先例）；**igraph**（大规模图算法形态参照）。
- **判定**：**学**（算法定义）+**造**（简化实现：PageRank 幂迭代/LPA 纯 stdlib 百行级）。**原创组合**：社区检测×propose 对账是"AI 梳理 vs 图论"的交叉验证，叙事完整。
- **成本**：中。优先级：**亮点**。

### R2. co-change 隐式耦合边
- **是什么**：git log 挖掘文件共现矩阵→"改 A 必改 B"成为 facts.db 一等公民边类型（CO_CHANGED）——显式调用边之外的隐式耦合入图，slices/structure 验证器与 dossier 影响面可消费。
- **轮子**：**code-maat**（Tornhill co-change 矩阵——挖掘算法权威）；**CodeScene**（temporal coupling 商业实现参照）。
- **判定**：**学**（共现窗口与阈值语义）+**造**（边类型扩展走 facts_schema.sql 迁移；ETL 面=git log 解析纯 stdlib）。与 v10-A1 区分：A1 是度量曲线，这是边入图。
- **成本**：中-高（动 schema+ETL）。优先级：**亮点/硬核**（需设计稿）。

### R3. 复杂度度量族
- **是什么**：圈复杂度/认知复杂度/可维护性指数入 pathology 面。
- **轮子**：**lizard**（多语言圈复杂度——21 语言覆盖形态参照）、**radon**（Python 复杂度度量权威）、**SonarQube 认知复杂度**（认知复杂度白皮书定义）。
- **判定**：**学**（度量定义与阈值惯例：圈复杂度>10 告警线）+**造**（每引擎的 AST 面上加复杂度计数——21 引擎逐个加，per-language 分步）。
- **成本**：中（21 语言面广）。优先级：甜点偏后（py/ts 先行验证形态）。

### R4. 仓库数字画像
- **是什么**：描述性统计体检——耦合分布 Gini 系数/模块大小幂律检验/边密度/扇入扇出分布——census 的统计深化。
- **轮子**：**scc/tokei**（语言统计形态参照）；**complexity-report**（度量报告先例）。
- **判定**：**造**（纯 stdlib 统计——Gini/幂律拟合百行级；输出进 dossier 或独立报告）。
- **成本**：低。优先级：甜点。

## S. 管道自身智能化（finding 质量闭环）

### S5. finding 聚合
- **是什么**：同根因 finding 去重聚类（一个环产生 N 条 finding→归组呈现）。
- **轮子**：**Sentry grouping**（fingerprint 聚组语义）。与 v10-B6 区分：那是外部日志证据源，这是自家 finding 面。
- **判定**：**学**（指纹设计：根因符号集哈希）+**造**（dossier/report 聚合呈现层）。
- **成本**：中。优先级：甜点。

### S6. finding 优先级评分
- **是什么**：置信度×影响面×修复成本估计→finding 排序（现在是无序清单）。
- **轮子**：**SonarQube quality gate**（评级与阈值语义）。
- **判定**：**学**（评分维度设计）+**造**（公式开放可解释——不学黑盒，权重进 structure JSON 可配）。
- **成本**：低-中。优先级：甜点偏后。

### S7. 反馈环降权
- **是什么**：verdict/拒绝历史反馈进 finding 优先级——AI 老拒绝某类 finding→自动降权；**治理闭环原创点**（decisions 表底座已有）。
- **轮子**：**推荐系统隐式反馈**（协同过滤思想——无专门"架构 finding 降权"轮子=空缺点）。
- **判定**：**造**（decisions 表聚合统计→规则化降权；**红线：降权不删除**——finding 仍在，只调序+留痕原因）。
- **成本**：中。优先级：**亮点**（原创，与 curate 闭环叙事衔接）。

### S8. 阈值敏感度分析
- **是什么**：各引擎阈值扫描输出敏感度曲线（帮用户选 jscpd 阈值/deadcode 天数）。
- **轮子**：**scikit-learn validation curve**（超参敏感度曲线概念——只学形态不引入）。
- **判定**：**造**（阈值扫描=同仓多次跑引擎，输出 finding 数×阈值曲线 JSON+图）。
- **成本**：低-中。优先级：探索（先攒真实"选阈值难"案例）。
- **状态**：**已完成**（2026-11-21 甜点穿插批 #213）——`vrp sweep <repo>`（scikit-learn validation curve 只学形态不引库）：离线阈值敏感度扫描——不重跑引擎，纯 findings 落盘 payload 值域重切（读侧直方图）；minTokens 20-200 步长 10/minLines 5-50 步长 5 双网格×计数单调不增曲线（计数=findings 值≥阈值，悬崖点=相邻网格最大绝对落差——选阈值参考：悬崖右侧=噪音快速衰减区）；jscpd 默认 50 在 tokens 曲线标 current；本仓真数据实证：s2-jscpd 1018 条 P2，悬崖 60 tokens 处 -422 落差；**可扫面诚实边界**：仅 jscpd tokens/lines 有数值 payload 可扫，规则面布尔命中/deadcode/vulture 无数值阈值字段→NON_SWEEPABLE_NOTES 记档不硬造；报告非门 rc 恒 0。

## T. 消费者特化输出

### T9. PR review 格式输出
- **是什么**：finding→GitHub review comments 格式（本地生成 JSON/patch 留档供人贴——零服务端红线内）。
- **轮子**：**reviewdog**（review comment 格式与行锚定语义）；GitHub Review Comments API schema（格式权威）。
- **判定**：**学**（comment payload 格式）+**造**（SARIF→review comments 转换器；行锚定复用 report 链 #L{n} 经验）。
- **成本**：低-中。优先级：甜点。

### T10. 迁移前评估报告
- **是什么**：目标仓"上 vrp 前评估"——census+probe+预估命中哪些病理+收益预估，**降低试用门槛**。
- **轮子**：**SonarQube onboarding scan**（首次扫描形态）；**Code Climate quickstart**（接入流程参照）。
- **判定**：**造**（census/probe 已有，差组装+预估叙事模板）。
- **成本**：低-中。优先级：**甜点**（新仓接入直接受益）。

### T11. 代码导览报告
- **是什么**：面向新人的模块导览（每模块一句话职责+建议阅读顺序）——curated 数据已有，叙事模板不同。与 v10-E14 skill 区分：这是输出产物非操作协议。
- **轮子**：**VS Code Code Tour**（导览步骤化形态）；**Diátaxis tutorial**（教学文档结构）。
- **判定**：**造**（curate 消费面新增导览模板）。
- **成本**：低。优先级：甜点偏后。

### T12. executive summary
- **是什么**：非技术一页纸（技术债量化+风险热力+趋势箭头）。
- **轮子**：无现成轮子（原创——"架构债高管一页纸"工具缺位）。
- **判定**：**造**（dossier 消费面+措辞模板）。风险：措辞主观性强，先攒用户需求。
- **成本**：中。优先级：探索。
- **状态**：**已完成**（2026-11-29 #254）——`vrp brief`：六 sections（repo 基线/codebase 规模/技术债按病理聚合计数+per_1000_symbols 密度/风险集中度 top5 文件占比/治理在册 slices·structure·事务计数/趋势箭头）；趋势不造新表——runtime_evidence caller_key='brief' append-only 快照对比（首跑诚实无趋势，复跑出 rising/falling/flat 词——ASCII 纪律无箭头字符）；措辞纪律"candidates not confirmed defects"（确认与处置走 curate/review/事务闸门，一页纸只量化不加判断）；--json 机读面；CLI 71 子命令。

## U. 部署形态/分发

### U13. zipapp 单文件分发
- **是什么**：`python vrp.pyz`——stdlib zipapp 打包，**零安装试用**（比 pipx 门槛更低）。
- **轮子**：**zipapp**（stdlib——零新依赖）；**pipx/uv**（安装生态定位参照：pipx 是"已决定用"后的安装，pyz 是"试用前"的触达）。
- **判定**：**绕**（stdlib 直接用；vendored 资源打包验证是主要工作——zip 内资源路径访问）。
- **成本**：低-中。优先级：**甜点**（发布分发面补全，配合 v0.1.3 可做）。

### U14. `vrp docs` 本地文档
- **是什么**：docs/ 打包进 wheel+`vrp docs` 本地打开。
- **轮子**：**wheel data files**（打包机制——MANIFEST.in/package-data）。
- **判定**：**造**（打包配置+打开浏览器动作）。
- **成本**：低。优先级：探索。

### U15. shell 矩阵验证
- **是什么**：run_tree 进程治理在 PS 5.1/Pwsh7/cmd/bash/Git-Bash 下行为矩阵测试（现只实测 PS 5.1）。
- **轮子**：**rustc CI 矩阵**（多平台测试面组织思想——本地脚本矩阵非 CI）；**GitHub Actions matrix**（矩阵命名参照）。
- **判定**：**造**（本地矩阵探针脚本；不引 CI——三红线）。
- **成本**：中（每 shell 的进程树击杀语义差异需逐个实测）。
- **优先级**：探索（出跨 shell bug 时再补——坑驱动）。

### U16. 容器运行说明
- **是什么**：Docker 内跑 vrp 注意事项文档（git/locale/时区/进程击杀信号面）。
- **轮子**：Docker 官方 Python 镜像惯例（文档参照）。
- **判定**：**造**（纯文档；风险点预研：POSIX 进程组击杀在容器 PID 1 的行为）。
- **成本**：低。优先级：探索。

## V. Schema 演进/数据契约

### V17. schema 迁移测试矩阵
- **是什么**：facts.db 旧版本库→新版本 upgrade 路径全覆盖测试。
- **轮子**：**Django migrations/alembic**（迁移链思想：线性链+每步测试）；**sqlite3 user_version**（SQLite 原生 schema 版本机制）。
- **判定**：**学**（迁移链组织）+**造**（旧版库 fixture 集合×迁移路径断言——本仓 schema 变更频率低，成本可控）。
- **成本**：低-中。优先级：探索（下次 schema 变更时顺势建立）。
- **状态**：**已完成**（2026-11-21，#205 批⑦ rider）——"下次 schema 变更时顺势建立"触发条件兑现（BB1 动 schema）：`etl.py` `MIGRATIONS` 线性迁移链（学 alembic 链思想零依赖自建——先 ALTER 后 executescript 视图硬约束）+`PRAGMA user_version = 2`+旧版库 fixture 矩阵（tests/test_migrations.py 8 件：v0 升级/幂等/视图替换/链形状/半迁移探测/迁移后写入面）。

### V18. 只读 API 稳定化
- **是什么**：facts.db 表结构对外部工具的版本承诺（schema 兼容政策文档化——第三方直接读库的契约）。
- **轮子**：**semver**（版本语义）；JSON Schema versioning 实践（参照）。
- **判定**：**造**（政策文档+schema 版本号对外文档化）。**反向风险**：公开承诺=变更成本上升——发布早期（v0.x）宜承诺"破坏性变更随 minor 走"宽松政策。
- **成本**：低（文档）。优先级：探索。
- **状态**：**已完成**（2026-11-21，#205 批⑦ rider）——政策文档定稿 docs/schema版本承诺.md：user_version 语义/N-1 库可迁移承诺/v0.x"破坏性变更随 minor"宽松政策（本节反向风险记档落地）/迁移链工程规则/v1 保留基线槽说明。

### V19. 事件溯源
- **是什么**：ETL/curate/transact 全操作 append-only 事件流（审计+回放）。
- **轮子**：**event sourcing**（Fowler 模式文章）；**git reflog**（本地操作日志形态）。
- **判定**：**造**（事件表+回放器）。成本高；verdicts JSONL 已是局部先例。
- **成本**：高。优先级：探索（V17/V18 稳定后再议）。

## W. 定位/对照

### W20. 竞品对照矩阵
- **是什么**：与 SonarQube/CodeScene/deptrac/import-linter 能力对照表——自我定位校准+口碑材料。
- **轮子**：各家官方 comparison 页（形态参照——注意单方对照的偏颇风险，标注"以对家文档为准，欢迎 PR 修正"）。
- **判定**：**造**（纯文档；**纪律**：只引对家公开文档声称的能力，不贬损——#153 宁缺勿错同源）。
- **成本**：低。优先级：甜点。

### W21. 理论出处映射
- **是什么**：P 码↔Martin 原则、层 DAG↔Clean Architecture 等概念与经典书/论文映射——glossary（v11-Q24）的"理论维度"延伸。
- **轮子**：**Clean Architecture**（Martin）、**POSA**、Stability/Abstractness 度量论文（Martin, IEEE Software 2000）。
- **判定**：**造**（纯文档；Q24 glossary 的姊妹篇，可同批）。
- **成本**：极低。优先级：甜点（与 Q24 同批做）。

## X. 极端规模

### X22. 超大仓分片索引

> **状态注记**：**触发条件负结果实证（2026-11-22 #216 本机样例战役）**：StarMarkDesktop 本地真实仓（113,546 文件/2,027 commits/1,525 .py+少量 C#）全量 ETL 280.1s/30,750 符号/101,113 边——**未达 >10 万符号阈值亦未超痛阈**；etl 对大文件树健壮（walk+hash 面无瓶颈），s2 47.5s/report 均正常。维持探索；触发条件不变（>10 万符号或 ETL 耗时超痛阈——当前最大实测样本距阈值 3 倍余量）。

- **是什么**：>10 万符号仓的目录树分片 ETL（ATTACH 分库）——J8 增量化（v11）的**姊妹问题**（横向分区 vs 纵向增量）。
- **轮子**：**SQLite ATTACH**（分库查询官方机制）；**Vitess/分库分表**（分区键选择思想——过重，只取"分区键=目录前缀"的直觉）。
- **判定**：**造**（需设计稿：分区键/dossier 跨分库聚合/复现性红线在分库下的语义）。**真实需求未证**：现有最大 dogfood 仓（tsa 1.5 万 finding）未触瓶颈——**先攒规模案例再立项**。
- **成本**：高。优先级：探索（J8 先行）。

### X23. 资源预算模式
- **是什么**：内存/时间硬顶+分级降级（超预算砍深度不砍全——诚实标注降级面）。
- **轮子**：**v9 §4 cap 降级路径**（本仓先例——超大仓数据切片 cap 降级+诚实标注）；`--budget` flag 已有雏形（超时预算）。
- **判定**：**造**（预算探测器+降级矩阵：哪个引擎先降级、降级如何呈现）。
- **成本**：中。优先级：探索（与 X22/J8 联动：增量/分片落地时一并设计）。

## Y. 交互探索

### Y24. `vrp shell` REPL
- **是什么**：交互式查询 facts.db（常用查询模板+补全）。
- **轮子**：**sqlite3 REPL**（交互形态）；**datasette**（只读探索体验标杆——只学其查询模板/分页形态，CLI 化不学其服务端）。
- **判定**：**绕**（code.interact stdlib 起步+预置查询模板；复杂度控制：MCP 工具族已覆盖程序化查询，REPL 只补"人肉探索"面）。
- **成本**：低-中。优先级：探索。
- **状态**：**已完成**（2026-11-29，#259——`vrp shell`：code.interact REPL+预置查询模板命名空间（tables/schema/q/sym/callers/callees/slices/structure——datasette 学"常用查询先行"，datasette 服务端形态不学）；只读连接（dbpath.ro_connect mode=ro）；非 TTY 诚实退出 rc=1（chat 先例：管道模式不静默降级，脚本化指路 mcp）；模板全参数绑定 SQL（动态表名 f-string 内插标识符 {table} 在 SQL census 白名单内）；补全面（IDE 级补全）诚实不做——交互补全面由消费者终端/REPL 自带；触发条件兑现=批量授权批 #250 §4 执行序 Y24/Y25 位）

### Y25. Notebook 导出
- **是什么**：分析结果导出 .ipynb（预置查询单元的静态 JSON）——零服务端。
- **轮子**：**jupytext**（notebook 格式转换生态）；.ipynb JSON schema（格式权威）。
- **判定**：**造**（dossier→notebook 模板）。风险：消费者是否真用 notebook 存疑。
- **成本**：低-中。优先级：探索。
- **状态**：**已完成**（2026-11-29，#259——`vrp notebook`：nbformat 4 JSON schema 手写导出（jupytext/nbformat 库不引入——零第三方依赖红线）；预置查询单元 8 cells（2 markdown+6 code：表概览/关键表 schema/符号查找/调用枢纽/切片+结构/findings 概览）；确定性字节（无时间戳、单元引用仓相对 URI .vrp/facts.db——M17 同纪律，工件跨机可同步可运行）；测试面含"逐 code 单元 exec 冒烟"（消费者路径真 SQL 对真 schema）；CLI 74→76（+shell）；触发条件兑现=批量授权批 #250 §4 执行序 Y24/Y25 位）

## Z. 运营健康

### Z26. vendored 上游跟踪 SOP
- **是什么**：archify/ECharts/difftastic/ast-grep 上游新版本周期审查流程（离线世界的手动 dependabot）。
- **轮子**：**dependabot**（自动化理念参照——我们离线改为 SOP 文档：季度检查+升级评估清单）；本仓 bootstrap 版本钉（已有底座）。
- **判定**：**造**（纯文档 SOP+检查清单）。
- **成本**：极低。优先级：甜点。

### Z27. vendor license 合规登记
- **是什么**：vendored 代码 license 全清单+兼容矩阵。
- **轮子**：**ScanCode**（license 检测概念参照——只对自己 vendor 面做人工登记）。
- **判定**：**造**（纯文档；vendored 四件+bootstrap 引擎的 license 逐个登记）。
- **成本**：极低。优先级：甜点（发布工程补全面）。

### Z28. 致谢/轮子来源页
- **是什么**：40+ 学过的工具全清单致谢——口碑运营（上游可能反链）；轮子学习方法论（#147-#150 系列纪律）的公开呈现。
- **轮子**：OSS **ACKNOWLEDGMENTS/THIRD-PARTY-NOTICES** 惯例（形态参照）。
- **判定**：**造**（纯文档零代码）。
- **成本**：极低。优先级：**甜点**（与 W20 竞品矩阵同批做，README 链接即可触达）。

## 优先级总表

| 梯队 | 项 | 一句话 |
|---|---|---|
| 亮点 | R1 网络科学+propose 对账 | AI 梳理 vs 图论社区交叉验证 |
| 亮点 | S7 反馈环降权 | decisions 历史反馈降权，治理闭环原创 |
| 亮点 | R2 co-change 隐式耦合边 | "改 A 必改 B"入一等公民边，需设计稿 |
| 甜点 | T10 迁移前评估 | census+probe 组装，降低试用门槛 |
| 甜点 | U13 zipapp 分发 | stdlib 单文件 .pyz 零安装试用 |
| 甜点 | T9 PR review 格式 | SARIF→review comments 转换 |
| 甜点 | S5 finding 聚合 | Sentry fingerprint 语义 |
| 甜点 | R4 数字画像 | Gini/幂律纯 stdlib 统计 |
| 甜点 | W20 竞品对照矩阵 | 只引对家公开声明，欢迎 PR 修正 |
| 甜点 | W21 理论出处映射 | 与 Q24 glossary 姊妹篇同批 |
| 甜点 | Z26/Z27/Z28 运营三件 | SOP+license+致谢，全文档 |
| 甜点偏后 | R3 复杂度度量族 | py/ts 先行验证形态 |
| 甜点偏后 | S6 优先级评分 | 公式开放可解释 |
| 甜点偏后 | T11 代码导览 | curated 新叙事模板 |
| 硬核 | R2（同亮点） | ETL+schema 面设计稿 |
| 探索 | S8 阈值敏感度 | 先攒"选阈值难"案例 |
| 探索 | T12 executive 一页纸 | 措辞主观，先攒需求 |
| 探索 | U14 vrp docs | 打包配置 |
| 探索 | U15 shell 矩阵 | 坑驱动 |
| 探索 | U16 容器说明 | PID 1 信号面预研 |
| 探索 | V17 迁移矩阵 | 下次 schema 变更顺势建 |
| 探索 | V18 只读 API 政策 | v0.x 宽松承诺 |
| 探索 | V19 事件溯源 | V17/V18 稳定后议 |
| 探索 | X22 超大仓分片 | 先攒规模案例，J8 先行 |
| 探索 | X23 资源预算 | 与 X22/J8 联动设计 |
| 探索 | Y24 REPL | code.interact 起步 |
| 探索 | Y25 Notebook 导出 | 消费者存疑 |

## 三批全景与立项约定

- 三批合计 **71 项**（v10 十八+v11 二十五+本批二十八），维度全景：v10（时间/证据/执法/重构/AI/度量/出圈）、v11（安全/CLI/性能/发布/治理/协作/语言/互操作/文档守卫/可解释）、本批（分析科学/智能化/消费者特化/部署/Schema/定位/极端规模/交互/运营）。
- 立项约定同前两批：清单不自动立项；单项走设计稿→批准→实施；立项前复轮子调研（本文档调研时点 2026-11-17）。
- 跨批依赖链汇总：v11-J10 性能基线→v11-J8 增量→本批 X22 分片/X23 预算（规模线）；v11-Q24 glossary→本批 W21 理论映射（文档线）；v10-C9 修复闭环+本批 S7 反馈环（治理线）；v10-A1 时间线+本批 R2 co-change 边（时间线姊妹篇）。
- 收敛提醒：甜点区合计 20+ 项——**按需取用防清单膨胀**，每立项一批建议同步勾销已完成项（本清单系列 append-only，完成态以交接文档条目为准）。

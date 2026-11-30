PRAGMA foreign_keys = OFF;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS symbols (
    fid TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    qualified_name TEXT NOT NULL,
    label TEXT NOT NULL,
    name TEXT NOT NULL,
    file_path TEXT NOT NULL DEFAULT '',
    start_line INTEGER,
    end_line INTEGER,
    content_hash TEXT NOT NULL DEFAULT '',
    properties_json TEXT,
    -- #217 签名数据入库（schema v3）：CBM nodes.properties 的 signature/
    -- return_type/param_count 提取为可查询列（原样转存的 properties_json
    -- 保留不动——列是查询面正名非数据源切换）。参数级对账（N19）的 callee
    -- 面：caller 面在 edges.properties_json 的 args（CBM 原样）。提取是
    -- properties 字符串的纯函数——确定性保持。
    signature TEXT,
    return_type TEXT,
    param_count INTEGER,
    UNIQUE (project, qualified_name)
);
CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file_path);
CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name);
CREATE INDEX IF NOT EXISTS idx_symbols_label ON symbols(label);

CREATE TABLE IF NOT EXISTS edges (
    src_fid TEXT NOT NULL,
    dst_fid TEXT NOT NULL,
    type TEXT NOT NULL,
    evidence TEXT NOT NULL,
    strategy TEXT,
    confidence REAL,
    line INTEGER,
    properties_json TEXT,
    resolution_label TEXT
);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src_fid, type);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst_fid, type);
CREATE INDEX IF NOT EXISTS idx_edges_evidence ON edges(evidence);

CREATE TABLE IF NOT EXISTS usage_hints (
    src_fid TEXT NOT NULL,
    dst_fid TEXT NOT NULL,
    properties_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_usage_src ON usage_hints(src_fid);
CREATE INDEX IF NOT EXISTS idx_usage_dst ON usage_hints(dst_fid);

CREATE TABLE IF NOT EXISTS coverage_gaps (
    file_path TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_coverage_kind ON coverage_gaps(kind);

CREATE TABLE IF NOT EXISTS file_hashes (
    file_path TEXT PRIMARY KEY,
    hash TEXT NOT NULL
);

-- J8: ETL 增量化——自持久工作树快照（etl 时点全文件 sha256，非 CBM
-- file_hashes 转存：CBM 索引可能滞后工作树，D2）。文件级变更检测的
-- 唯一依据；每次 etl（全量/增量两路同构）整体重写，属 ETL 派生状态，
-- 不入 OWNED_TABLES。无时间戳（确定性红线）。
CREATE TABLE IF NOT EXISTS etl_file_state (
    file_path TEXT PRIMARY KEY,
    wt_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS history_coupling (
    src_fid TEXT NOT NULL,
    dst_fid TEXT NOT NULL,
    properties_json TEXT
);

CREATE TABLE IF NOT EXISTS test_linkage (
    test_fid TEXT NOT NULL,
    target_fid TEXT NOT NULL,
    source TEXT NOT NULL,
    properties_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_test_target ON test_linkage(target_fid);

CREATE TABLE IF NOT EXISTS runtime_evidence (
    id INTEGER PRIMARY KEY,
    caller_key TEXT,
    callee_key TEXT,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- #144 B 件：运行时调用证据（学 CBM ingest_traces）——观测到的 caller->callee
-- 对，qn 键非 fid（fid 随 content_hash 轮换，qn 跨 etl 稳定 = fid_ledger 同
-- 哲学）；per label 整批替换（同 label 重导入 = DELETE 后 INSERT）；跨 etl
-- 经 OWNED_TABLES 快照回灌存续。观测证据独立表，不并入静态 facts（CALLS
-- 边/视图零动——静态分析本体红线）。
CREATE TABLE IF NOT EXISTS runtime_calls (
    id INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    caller_qn TEXT NOT NULL,
    callee_qn TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_runtime_calls_label ON runtime_calls(label);
CREATE INDEX IF NOT EXISTS idx_runtime_calls_pair ON runtime_calls(caller_qn, callee_qn);

-- #267 B6-1 件 A：运行时日志证据（GMH 双向集成，设计稿-B6 已批）——观测到的
-- 模板化日志行聚合（label/module/kind/level/template 键 → count/first_ts/
-- last_ts；模板化外部化 D1b——生产者自带 template，VRP 零 Drain 树）；module=
-- 仓相对文件路径或模块名（可空，对账面 join 语义在对账函数）；per label 整批
-- 替换（traces 同型幂等）；跨 etl 经 OWNED_TABLES 快照回灌存续。观测证据独立
-- 表，不并入静态 facts（静态分析本体红线）；attrs 不入库（行键聚合口径）。
CREATE TABLE IF NOT EXISTS runtime_logs (
    id INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    module TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    level TEXT NOT NULL,
    template TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 1,
    first_ts INTEGER,
    last_ts INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_runtime_logs_label ON runtime_logs(label);
CREATE INDEX IF NOT EXISTS idx_runtime_logs_module ON runtime_logs(module, level);

-- #269 B6-4' 件 D：外部确认案卷索引（D4a 中立格式，设计稿-B6 已批）——外部
-- "已确认问题"卷宗（审计线案卷/自案卷/任意外部确认面），中立 JSON 摄入：
-- {"cases": [{"id", "file", "line", "severity", "summary"}], "label"}；
-- per label 整批替换（同 label 重导入 = DELETE 后 INSERT，logs/traces 同型
-- 幂等）；跨 etl 经 OWNED_TABLES 快照回灌存续。观测证据独立表，不并入静态
-- facts（静态分析本体红线）；互证面只读对账，不回写 findings/评分——
-- `vrp crosswise` 按 file+line 邻域 join findings 出 recall/佐证对账（静态
-- 分析器的诚实自检：哪些案有静态签名 VRP 漏检、哪些候选被案卷佐证）。
CREATE TABLE IF NOT EXISTS case_index (
    id INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    case_id TEXT NOT NULL,
    file TEXT NOT NULL,
    line INTEGER NOT NULL,
    severity TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_case_index_label ON case_index(label);
CREATE INDEX IF NOT EXISTS idx_case_index_file ON case_index(file, line);

CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY,
    pathology TEXT NOT NULL,
    kind TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'etl',
    anchor_fid TEXT,
    related_fid TEXT,
    file_path TEXT,
    start_line INTEGER,
    end_line INTEGER,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_findings_pathology ON findings(pathology);
CREATE INDEX IF NOT EXISTS idx_findings_source ON findings(source);
CREATE INDEX IF NOT EXISTS idx_findings_anchor ON findings(anchor_fid);

CREATE TABLE IF NOT EXISTS discrepancy_ledger (
    id INTEGER PRIMARY KEY,
    category TEXT NOT NULL,
    src_key TEXT,
    dst_key TEXT,
    cbm_edge_type TEXT,
    ca_confidence REAL,
    ca_provenance TEXT,
    detail_json TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_ledger_category ON discrepancy_ledger(category);

CREATE TABLE IF NOT EXISTS annotations (
    id INTEGER PRIMARY KEY,
    qualified_name TEXT NOT NULL,
    file_path TEXT NOT NULL DEFAULT '',
    start_line INTEGER,
    end_line INTEGER,
    symbol_hash TEXT NOT NULL DEFAULT '',
    window_hash TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT 'ai',
    kind TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_annotations_qn ON annotations(qualified_name);
CREATE INDEX IF NOT EXISTS idx_annotations_status ON annotations(status);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    tid TEXT NOT NULL,
    kind TEXT NOT NULL,
    declared_moves TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'proposed',
    payload_json TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_transactions_tid ON transactions(tid);

CREATE TABLE IF NOT EXISTS gate_results (
    id INTEGER PRIMARY KEY,
    gate TEXT NOT NULL,
    status TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_gate_results_gate ON gate_results(gate);

CREATE TABLE IF NOT EXISTS dossier_views (
    id INTEGER PRIMARY KEY,
    view TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_dossier_views_view ON dossier_views(view);

CREATE TABLE IF NOT EXISTS slices (
    id INTEGER PRIMARY KEY,
    slice_id TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    summary TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_slices_status ON slices(status);

CREATE TABLE IF NOT EXISTS structure (
    id INTEGER PRIMARY KEY,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- #189 M16：curate 三方合并的覆盖前快照（学 git merge base/ours/theirs）。
-- ingest 覆盖前把将被顶掉的旧行搬入本表（key=`slice:<slice_id>`/`structure`），
-- 每次覆盖刷新；base[k]=「最近一次被 ingest 覆盖前的样子」=与最近入库梳理的
-- 对比基线（非严格 git LCA——误报只偏保守方向，永不静默丢变更）。
-- 跨 etl 经 OWNED_TABLES 快照回灌存续（与 slices/structure 同生命周期）。
CREATE TABLE IF NOT EXISTS curate_base (
    key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_decisions_target ON decisions(kind, target_id);

CREATE TABLE IF NOT EXISTS fid_ledger (
    fid TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    qualified_name TEXT NOT NULL,
    file_path TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fid_ledger_qn ON fid_ledger(project, qualified_name);
CREATE INDEX IF NOT EXISTS idx_fid_ledger_file ON fid_ledger(file_path);

CREATE TABLE IF NOT EXISTS baseline (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- #161 R2：co-change 隐式耦合边（学 code-maat/Tornhill temporal coupling，
-- 公式全开放）。自研 git log 共现挖掘（--no-merges --name-only），与
-- history_coupling 不混写（语义不同源：CBM 黑盒路由 vs 自研透明——CBM
-- 链路零动）。行规范 file_a < file_b 字典序；文件路径键非 fid（路径跨
-- etl 稳定 = runtime_calls qn 键同哲学）；无时间戳列——数据自带 commit
-- 时间（first/last_co_change），同 HEAD 挖掘两次字节级同产物（复现性
-- 红线）。跨 etl 经 OWNED_TABLES 快照回灌存续（git 历史跨 etl 不变）。
CREATE TABLE IF NOT EXISTS co_changes (
    file_a TEXT NOT NULL,
    file_b TEXT NOT NULL,
    support INTEGER NOT NULL,
    changes_a INTEGER NOT NULL,
    changes_b INTEGER NOT NULL,
    confidence_ab REAL NOT NULL,
    confidence_ba REAL NOT NULL,
    first_co_change TEXT NOT NULL,
    last_co_change TEXT NOT NULL,
    PRIMARY KEY (file_a, file_b)
);

-- 批④ A3 前置：drift 复验历史事件流（A3 漂移预测的数据积累面——外推本体
-- 留触发池，积累 ≥10 批数据后再启动）。每次 _revalidate_ingested（etl 全量/
-- 增量/curate/curate_merge/MCP 五类时刻）落一行复验统计快照，git_head 为
-- 批次锚。跨 etl 经 OWNED_TABLES 快照回灌存续（历史跨重灌不丢）。
-- payload_json sort_keys 序列化（字节确定性）；created_at 事件时刻——
-- facts.db 本身非字节复现面（meta.etl_at/count_* 先例，红线绑下游产物）。
CREATE TABLE IF NOT EXISTS drift_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    git_head TEXT NOT NULL DEFAULT '',
    event TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}'
);

-- 批⑤ B4：测试覆盖对账（#203；traces #144 独立表+对账分类模式第三次复用）。
-- 外部 coverage.py JSON 报告导入（pytest --cov 生产者外部，零依赖红线）；
-- file_path 键（路径跨 etl 稳定 = co_changes/runtime_calls qn 键同哲学）；
-- per label 整批替换（同 label 重导入 = DELETE 后 INSERT，traces 同型）；
-- 跨 etl 经 OWNED_TABLES 快照回灌存续。行数组 sorted-set 序列化（字节
-- 确定）；created_at 导入时刻——facts.db 本身非字节复现面（drift_history
-- 先例，红线绑下游产物）。观测证据独立表，不并入静态 facts（test_linkage
-- 零动——静态分析本体红线）。
CREATE TABLE IF NOT EXISTS test_coverage (
    id INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    file_path TEXT NOT NULL,
    executed_lines_json TEXT NOT NULL,
    missing_lines_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_test_coverage_label ON test_coverage(label);
CREATE INDEX IF NOT EXISTS idx_test_coverage_file ON test_coverage(file_path);

DROP VIEW IF EXISTS v_hotspots;
-- P-3（跨项目实测 archify 案例）：fan_in_same_file = 同文件内 fan-in 边数；
-- fan_in_same_file_pct = 其占 fan_in 比例。CBM 对跨文件同名符号（浏览器全局桩
-- 如 requestAnimationFrame）合并计数产生假热点（fan-in 1000 而文件仅 329 行、
-- 真实同文件调用 37）——低 pct + 高 fan_in 即"跨文件同名合并假象"信号，辅助
-- 人工快速识别（诊断列，非自动裁决）。
CREATE VIEW v_hotspots AS
SELECT fid, qualified_name, label, file_path, fan_in, fan_out, hint_in, tests,
       fan_in_same_file, (fan_in + hint_in + tests) AS score,
       ROUND(100.0 * fan_in_same_file / MAX(fan_in, 1), 1) AS fan_in_same_file_pct
FROM (
    SELECT s.fid AS fid, s.qualified_name AS qualified_name, s.label AS label, s.file_path AS file_path,
           (SELECT COUNT(*) FROM edges e WHERE e.dst_fid = s.fid) AS fan_in,
           (SELECT COUNT(*) FROM edges e WHERE e.src_fid = s.fid) AS fan_out,
           (SELECT COUNT(*) FROM usage_hints u WHERE u.dst_fid = s.fid) AS hint_in,
           (SELECT COUNT(*) FROM test_linkage t WHERE t.target_fid = s.fid) AS tests,
           (SELECT COUNT(*) FROM edges e JOIN symbols ss ON ss.fid = e.src_fid
             WHERE e.dst_fid = s.fid AND ss.file_path = s.file_path) AS fan_in_same_file
    FROM symbols s
    WHERE s.file_path != ''
      AND s.file_path NOT GLOB '<*'
      AND s.file_path NOT GLOB '>*'
);

DROP VIEW IF EXISTS v_cycles;
CREATE VIEW v_cycles AS
SELECT a.src_fid AS fid_a, a.dst_fid AS fid_b
FROM edges a
JOIN edges b ON b.src_fid = a.dst_fid AND b.dst_fid = a.src_fid
WHERE a.src_fid < a.dst_fid
GROUP BY a.src_fid, a.dst_fid;

-- BB2 (#197): candidate universe is structural-only (synthetic/test trees stay
-- out); name-level false-positive classes (dunder / test hook / entry-point
-- name) are NOT excluded here — they surface as low confidence + reason via
-- s2_deadcode.classify (whole-word match, CGC #1332 substring incident lock).
DROP VIEW IF EXISTS v_dead_code;
CREATE VIEW v_dead_code AS
WITH cand AS (
  SELECT s.*, replace(s.file_path, '\', '/') AS norm
  FROM symbols s
  WHERE s.label IN ('Function', 'Method')
    AND s.file_path != ''
    AND s.name != ''
    AND s.file_path NOT GLOB '<*'
    AND s.file_path NOT GLOB '>*'
)
SELECT c.fid, c.qualified_name, c.label, c.file_path, c.name, c.start_line, c.end_line
FROM cand c
WHERE NOT (c.norm GLOB 'test_*' OR c.norm GLOB '*/test_*')
  AND c.norm NOT GLOB '*_test.go'
  AND c.norm NOT GLOB '*_test.py'
  AND c.norm NOT GLOB '*_test.rs'
  AND c.norm NOT GLOB '*_test.cpp'
  AND c.norm NOT GLOB '*_test.lua'
  AND c.norm NOT GLOB '*Test.java'
  AND c.norm NOT GLOB '*Test.kt'
  AND c.norm NOT GLOB '*Test.cs'
  AND c.norm NOT GLOB '*Test.php'
  AND c.norm NOT GLOB '*Spec.scala'
  AND c.norm NOT GLOB '*_spec.rb'
  AND c.norm NOT GLOB '*.test.ts*'
  AND c.norm NOT GLOB '*.spec.ts*'
  AND c.norm NOT GLOB '*.test.js*'
  AND c.norm NOT GLOB '*.spec.js*'
  AND c.norm NOT GLOB '*.test.tsx*'
  AND c.norm NOT GLOB '*.spec.tsx*'
  AND c.norm NOT GLOB '__tests__/*'
  AND c.norm NOT GLOB '*/__tests__/*'
  AND c.norm NOT GLOB 'tests/*'
  AND c.norm NOT GLOB '*/tests/*'
  AND c.norm NOT GLOB 'test/*'
  AND c.norm NOT GLOB '*/test/*'
  AND c.norm NOT GLOB 'spec/*'
  AND c.norm NOT GLOB '*/spec/*'
  AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.dst_fid = c.fid AND e.type IN ('CALLS', 'CALL_REFERENCE')
                    AND (e.resolution_label IS NULL OR e.resolution_label != 'AMBIGUOUS'))
  AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.dst_fid = c.fid AND e.type IN ('MENTIONS', 'SPAWNS'))
  AND NOT EXISTS (SELECT 1 FROM usage_hints u WHERE u.dst_fid = c.fid)
  AND NOT EXISTS (SELECT 1 FROM test_linkage t WHERE t.target_fid = c.fid);

DROP VIEW IF EXISTS v_dup_clusters;
CREATE VIEW v_dup_clusters AS
SELECT content_hash, COUNT(*) AS copies,
       GROUP_CONCAT(qualified_name, '|') AS members,
       GROUP_CONCAT(DISTINCT file_path) AS files
FROM symbols
WHERE content_hash != ''
GROUP BY content_hash
HAVING COUNT(*) > 1;

DROP VIEW IF EXISTS v_coupling;
CREATE VIEW v_coupling AS
SELECT sf.file_path AS file_a, st.file_path AS file_b, COUNT(*) AS edge_count
FROM edges e
JOIN symbols sf ON sf.fid = e.src_fid
JOIN symbols st ON st.fid = e.dst_fid
WHERE sf.file_path != st.file_path
  AND sf.file_path != ''
  AND st.file_path != ''
  AND sf.file_path NOT GLOB '<*'
  AND sf.file_path NOT GLOB '>*'
  AND st.file_path NOT GLOB '<*'
  AND st.file_path NOT GLOB '>*'
GROUP BY sf.file_path, st.file_path;

-- V17 (#205): PRAGMA user_version gates the migration chain in
-- etl.ensure_schema. 2 = BB1 resolution_label column (v1 is a reserved
-- pre-tracking baseline slot that no library ever actually held; 0 =
-- pre-tracking library of any historical shape). 3 = #217 symbol signature
-- columns (signature/return_type/param_count).
PRAGMA user_version = 3;

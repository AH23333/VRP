"""S1.5 ETL: CBM SQLite -> facts.db (v6 section 3 + 12)."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from . import __version__
from . import dbpath
from . import curate as curate_mod
from . import evidence as ev
from . import excludes
from . import procs
from . import s1_cbm, testsig

SCHEMA_PATH = Path(__file__).parent / "schema" / "facts_schema.sql"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm(path: str | None) -> str:
    return (path or "").replace("\\", "/")


class _ContentHasher:
    """J8：每文件恰一次盘 I/O（字节缓存双消费）——definition_hash 解码取行，
    wt_hash 整文件 sha256（etl_file_state 检测源，D2）。"""

    def __init__(self, repo: Path):
        self._repo = repo
        self._bytes: dict[str, bytes | None] = {}

    def _load(self, rel: str) -> bytes | None:
        if rel in self._bytes:
            return self._bytes[rel]
        data: bytes | None = None
        try:
            full = self._repo / rel
            if full.is_file():
                data = full.read_bytes()
        except OSError:
            data = None
        self._bytes[rel] = data
        return data

    def definition_hash(self, rel: str, start_line, end_line) -> str:
        if not rel or not start_line or not end_line:
            return ""
        data = self._load(rel)
        if not data:
            return ""
        lines = data.decode("utf-8", errors="replace").splitlines()
        start = max(int(start_line) - 1, 0)
        end = min(int(end_line), len(lines))
        if start >= end:
            return ""
        chunk = "\n".join(lines[start:end])
        return hashlib.sha256(chunk.encode("utf-8", errors="replace")).hexdigest()

    def wt_hash(self, rel: str) -> str:
        data = self._load(rel)
        if not data:
            return ""
        return hashlib.sha256(data).hexdigest()


def cast_fid(project: str, qualified_name: str, content_hash: str) -> str:
    raw = f"{project}|{qualified_name}|{content_hash}"
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()


def anchor_qn(qn: str, cbm_project: str, ns: str) -> str:
    """#262：CBM qualified_name 从 CBM project 前缀重锚到稳定命名空间 ns。

    CBM workspace 上下文可能无视 --name 从全路径派生 project（2026-11-29
    双库坑：库文件名/行 project 域随上下文翻转），CBM 侧 qn 的 project
    前缀随之翻转。规则（fid/qn 命名空间锚 vrp 稳定名，不锚 CBM 库文件名）：
    - qn 以 "<cbm_project>." 开头：剥 CBM 前缀，换锚 "<ns>." + 余段；
    - qn == cbm_project（Project 根节点）：直接 ns；
    - 其余（无 project 前缀，如合成夹具/异形 qn）：原样保留——
      fid 的 project 段仍锚 ns，qn 不强行加前缀。
    cbm_project == ns 时幂等（正常路径字节不变，增量携带零扰动）。
    """
    if qn == cbm_project:
        return ns
    if cbm_project and qn.startswith(cbm_project + "."):
        return ns + qn[len(cbm_project):]
    return qn


def _decode_props(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


OWNED_TABLES = (
    "annotations",
    "transactions",
    "gate_results",
    "dossier_views",
    "baseline",
    "runtime_evidence",
    "runtime_calls",
    "runtime_logs",
    "case_index",
    "slices",
    "structure",
    "curate_base",
    "decisions",
    "fid_ledger",
    "co_changes",
    "drift_history",
    "test_coverage",
)


def _migrate_v2_add_resolution_label(con: sqlite3.Connection) -> None:
    """V17 first column migration (BB1 #205). Idempotent: probes
    PRAGMA table_info so re-runs and partially-migrated libraries never hit
    'duplicate column name'. Must run BEFORE the schema executescript -
    v_dead_code's new view body references resolution_label and CREATE VIEW
    fails on a library that lacks the column. A brand-new (table-less)
    library skips the ALTER: the executescript builds the full table with
    the column already in place."""
    cols = [row[1] for row in con.execute("PRAGMA table_info(edges)")]
    if cols and "resolution_label" not in cols:
        con.execute("ALTER TABLE edges ADD COLUMN resolution_label TEXT")
    con.commit()


def _migrate_v3_add_symbol_signature(con: sqlite3.Connection) -> None:
    """Schema v3 (#217): symbol signature columns. Same idempotent
    column-probe pattern as v2 (BB1). No view references the new columns,
    so executescript ordering carries no extra constraint here."""
    cols = [row[1] for row in con.execute("PRAGMA table_info(symbols)")]
    if cols and "signature" not in cols:
        con.execute("ALTER TABLE symbols ADD COLUMN signature TEXT")
    if cols and "return_type" not in cols:
        con.execute("ALTER TABLE symbols ADD COLUMN return_type TEXT")
    if cols and "param_count" not in cols:
        con.execute("ALTER TABLE symbols ADD COLUMN param_count INTEGER")
    con.commit()


MIGRATIONS: list[tuple[int, Callable[[sqlite3.Connection], None]]] = [
    (2, _migrate_v2_add_resolution_label),
    (3, _migrate_v3_add_symbol_signature),
]


def ensure_schema(con: sqlite3.Connection) -> None:
    current = con.execute("PRAGMA user_version").fetchone()[0]
    for _target, migrate in MIGRATIONS:
        if _target > current:
            migrate(con)
    con.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    con.commit()


def current_git_head(repo: Path) -> str:
    """HEAD commit of repo, or '' when repo is not a git checkout."""
    try:
        res = procs.run_tree(["git", "rev-parse", "HEAD"], cwd=repo, timeout=30)
    except OSError:
        return ""
    if res["timed_out"] or res["returncode"] != 0:
        return ""
    return (res["stdout"] or "").strip()


def check_facts_freshness(con: sqlite3.Connection, repo: Path) -> None:
    """Hard-fail (M4) when facts.db was built against a different HEAD.

    Raises RuntimeError - the CLI boundary turns that into an error exit.
    A db without a recorded git_head (pre-freshness build) counts as stale.
    """
    row = con.execute("SELECT value FROM meta WHERE key = 'git_head'").fetchone()
    if row is None:
        raise RuntimeError(
            f"facts.db is stale: no git_head recorded (built before freshness tracking) "
            f"- re-run 'vrp etl {repo}'"
        )
    current = current_git_head(repo)
    if row[0] != current:
        raise RuntimeError(
            f"facts.db is stale: recorded git_head={row[0] or '(none)'} != "
            f"current HEAD={current or '(none)'} - re-run 'vrp etl {repo}'"
        )


def snapshot_owned(db_path: Path) -> dict[str, tuple[list[str], list[tuple]]]:
    """OWNED_TABLES + 非 etl findings 快照。

    每表记录 (cols, rows)——恢复端按列名对齐写入：schema 演化（升级加列/
    调序）时旧快照按名落位，不错位、不硬崩（新列补 NULL，废弃列丢弃）。
    """
    if not db_path.exists():
        return {}
    con = dbpath.ro_connect(db_path)
    snap: dict[str, tuple[list[str], list[tuple]]] = {}
    try:
        for table in OWNED_TABLES:
            try:
                cur = con.execute(f"SELECT * FROM {table}")
                cols = [d[0] for d in cur.description]
                snap[table] = (cols, cur.fetchall())
            except sqlite3.OperationalError:
                pass
        try:
            cur = con.execute("SELECT * FROM findings WHERE source != 'etl'")
            snap["findings_kept"] = ([d[0] for d in cur.description], cur.fetchall())
        except sqlite3.OperationalError:
            pass
    finally:
        con.close()
    return snap


def _restore_table(dst: sqlite3.Connection, table: str, cols: list[str], rows: list[tuple]) -> str | None:
    """按列名对齐恢复：快照列名 → 新库列序映射（缺源补 NULL，废列丢弃）。

    缺源列撞 NOT NULL 无默认（schema 演化跨列）时整表跳过（SAVEPOINT
    回滚半写）并返回警告——诚实上报优于部分恢复或硬崩。
    """
    new_cols = [r[1] for r in dst.execute(f"PRAGMA table_info({table})")]
    if not new_cols:
        return f"{table}: removed from current schema, snapshot skipped"
    pos = {c: i for i, c in enumerate(cols)}
    mapped = [tuple(row[pos[c]] if c in pos else None for c in new_cols) for row in rows]
    collist = ",".join(f'"{c}"' for c in new_cols)
    placeholders = ",".join("?" * len(new_cols))
    dst.execute("SAVEPOINT restore_table")
    try:
        dst.executemany(f"INSERT OR REPLACE INTO {table} ({collist}) VALUES ({placeholders})", mapped)
    except sqlite3.IntegrityError:
        dst.execute("ROLLBACK TO restore_table")
        dst.execute("RELEASE restore_table")
        return f"{table}: snapshot rows violate current schema constraints, skipped"
    dst.execute("RELEASE restore_table")
    return None


def restore_owned(dst: sqlite3.Connection, snap: dict[str, tuple[list[str], list[tuple]]]) -> list[str]:
    """恢复快照；返回诚实警告清单（schema 演化无法落位的表）。"""
    warnings: list[str] = []
    for table in OWNED_TABLES:
        entry = snap.get(table)
        if not entry:
            continue
        cols, rows = entry
        if rows:
            warn = _restore_table(dst, table, cols, rows)
            if warn:
                warnings.append(warn)
    kept = snap.get("findings_kept")
    if kept:
        cols, rows = kept
        if rows:
            warn = _restore_table(dst, "findings", cols, rows)
            if warn:
                warnings.append(warn)
    return warnings


def run_etl(
    repo: Path,
    cbm_name: str,
    out_db: Path | None = None,
    full: bool = False,
    exclude: excludes.ExcludeFilter | None = None,
) -> dict:
    repo = repo.resolve()
    db_path = s1_cbm.find_cbm_db(cbm_name, str(repo))
    if db_path is None:
        raise FileNotFoundError(
            f"CBM db not found for project '{cbm_name}' (nor by repo provenance): "
            f"{s1_cbm.cbm_db_path(cbm_name, repo)}"
        )
    # #262：project=CBM 库文件名 stem（CBM 行过滤键，随 CBM 择名翻转）；
    # ns=cbm_name（vrp 稳定名）——fid/qn/symbols.project/meta.cbm_project
    # 命名空间全部锚 ns，CBM 择名漂移不再翻转 facts 命名空间。
    project = db_path.stem
    ns = cbm_name
    s1_cbm.verify_cbm_schema(db_path)
    store_meta = s1_cbm.read_store_meta(db_path)
    out_db = out_db or (repo / ".vrp" / "facts.db")
    out_db.parent.mkdir(parents=True, exist_ok=True)

    # J8：默认先试增量（D5 默认自动）——增量是优化，永不改语义：闸门未过
    # （FullFallback）或增量内部任何异常都自动回落下面的全量重建；
    # full=True（CLI --full 逃生舱）跳过增量尝试。
    # X22 件 B：排除面改变收录集——增量只能挡新进、不能追溯移除已收录
    # 符号，exclude 激活时跳过增量一律全量重建（排除的旧符号必须消失）。
    fallback = ""
    if not full and exclude is None and out_db.exists():
        from . import etl_incremental

        try:
            return etl_incremental.run(repo, db_path, out_db, project, ns, store_meta)
        except etl_incremental.FullFallback as reason:
            fallback = str(reason)
        except Exception as reason:  # noqa: BLE001 - D5 合同：增量内部异常回落全量
            fallback = f"internal error: {reason}"
    elif full:
        pass
    elif exclude is not None:
        fallback = "exclude active - full rebuild (incremental cannot retro-remove excluded symbols)"
    else:
        fallback = "no existing facts.db"

    t0 = time.perf_counter()
    snap = snapshot_owned(out_db)
    # #329：硬崩残留检测（SIGKILL/断电时 except 清理不执行，旧 pid 的
    # tmp-<pid> 本运行 L329 unlink 只清自己 pid 名，残留永不消）。
    # 只报告不清理：另一活跃 run 可能正持有 tmp-<otherpid>（并发 run
    # 互踩 defer 项），清理有误删风险——报告并发安全。
    stale_tmp = sorted(
        p.name for p in out_db.parent.glob(f"{out_db.name}.tmp-*")
    )
    # Build the new database in a same-directory temp file and only swap it
    # over the old one after a successful commit, so a mid-run failure leaves
    # the previous facts.db intact (H2).
    tmp_db = out_db.with_name(f"{out_db.name}.tmp-{os.getpid()}")
    tmp_db.unlink(missing_ok=True)
    dst = sqlite3.connect(tmp_db)
    try:
        dst.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        restore_warnings = restore_owned(dst, snap)

        src = s1_cbm.connect_ro(db_path)
        hasher = _ContentHasher(repo)

        stats: dict[str, object] = {"mode": "full"}
        if stale_tmp:
            stats["stale_tmp_found"] = len(stale_tmp)
        if fallback:
            stats["incremental_fallback"] = fallback[:200]
        if restore_warnings:
            stats["restore_warnings"] = "; ".join(restore_warnings)
        try:
            t = time.perf_counter()
            fid_by_id, file_by_id, replaced, excluded_ids = _etl_symbols(
                dst, src, hasher, project, ns, repo, exclude
            )
            stats["t_symbols_s"] = round(time.perf_counter() - t, 3)
            # #296 语义对齐（探针实证多报）：len(fid_by_id) 在 M1 同 qn 重复
            # 节点场景数的是「收录 node 数」（同 qn 两 node 两 fid 都计），
            # 而库表 UNIQUE(project, qualified_name) 实际只落一行——stats
            # 与 status counts.symbols / 增量路径（L399 库内总量语义）三面
            # 不一致；改为库内总量（COUNT 查表），三面同源。
            stats["symbols"] = dst.execute(
                "SELECT COUNT(*) FROM symbols WHERE project = ?", (ns,)
            ).fetchone()[0]
            if exclude is not None:
                # X22 件 B：排除审计计数（exclude 激活才出现——面零变化红线）
                stats["excluded_symbols"] = len(excluded_ids)
            t = time.perf_counter()
            stats.update(_etl_edges(dst, src, project, fid_by_id, file_by_id, replaced, excluded_ids))
            stats["t_edges_s"] = round(time.perf_counter() - t, 3)
            t = time.perf_counter()
            stats.update(_etl_coverage(dst, src, project))
            stats["file_state"] = write_file_state(dst, hasher, src, project)
            stats["t_coverage_s"] = round(time.perf_counter() - t, 3)
            # P-1: 产物噪音提示（在 tmp 库上计算，落盘在 os.replace 之后）
            noise = detect_artifact_noise(dst)
            stats["artifact_hints"] = len(noise["hints"])
            # F2 (curate drift governance): this rebuild is THE moment fids rotate,
            # so the restored curate artifacts are revalidated here - drifted ones
            # get marked stale and the "fake active" window closes. Covers all
            # three write paths (etl / run / transact G1 promote), which all go
            # through run_etl.
            revalidated = curate_mod._revalidate_ingested(
                dst, git_head=current_git_head(repo), event="etl-full"
            )
            stats["curate_stale_slices"] = len(revalidated["slices"])
            stats["curate_stale_structure"] = 1 if revalidated["structure"] else 0
            stats["t_total_s"] = round(time.perf_counter() - t0, 3)
            _write_meta(dst, ns, store_meta, repo, stats)
            dst.commit()
        finally:
            src.close()
        dst.close()
        os.replace(tmp_db, out_db)
    except (Exception, KeyboardInterrupt):
        # 清理后重抛边界对 Ctrl-C 同样成立：KeyboardInterrupt 不是 Exception
        # 子类，只捕 Exception 会让 KI 绕过 dst.close()/tmp 清理裸逃——
        # .vrp/facts.db.tmp-<pid> 带着打开的句柄泄漏（Windows 上锁死文件，
        # pid 后缀异名后续运行也永不清理）。恢复清理后原样重抛。
        dst.close()
        tmp_db.unlink(missing_ok=True)
        raise

    # P-1: hints 落盘 .vrp/artifact-hints.json（提示性产物，每次 etl 覆写）
    (out_db.parent / "artifact-hints.json").write_text(
        json.dumps(noise, ensure_ascii=False, indent=2), encoding="utf-8"
    , newline="\n")

    stats["facts_db"] = str(out_db)
    return stats


def cbm_file_set(src: sqlite3.Connection, project: str) -> set[str]:
    """J8：CBM 当前文件集（归一化路径）——检测范围对齐 CBM 文件面，不扩面。"""
    return {_norm(r[0]) for r in src.execute("SELECT rel_path FROM file_hashes WHERE project = ?", (project,))}


def write_file_state(dst: sqlite3.Connection, hasher: _ContentHasher, src: sqlite3.Connection, project: str) -> int:
    """J8：etl_file_state 整体重写（全量/增量两路同构，行集等价由构造保证）。

    wt_hash=工作树实读（D2 自持久快照），非 CBM file_hashes 转存——CBM
    索引可能滞后工作树，信任它会开"增量≠全量"语义缺口。无时间戳。
    """
    rows = []
    for path in sorted(cbm_file_set(src, project)):
        rows.append((path, hasher.wt_hash(path)))
    dst.execute("DELETE FROM etl_file_state")
    dst.executemany("INSERT OR REPLACE INTO etl_file_state (file_path, wt_hash) VALUES (?,?)", rows)
    return len(rows)


def _similar_to_payload(props: dict) -> str:
    return json.dumps({"jaccard": props.get("jaccard"), "same_file": props.get("same_file")})


def _extract_signature(props: str | None) -> tuple[str | None, str | None, int | None]:
    """#217: pull (signature, return_type, param_count) out of CBM
    nodes.properties JSON. Pure function of the properties string
    (determinism red line). Absent / non-JSON / non-dict / wrong-typed
    values degrade to NULL columns - verbatim properties_json remains the
    source of truth; columns are the queryable face."""
    if not props:
        return (None, None, None)
    try:
        d = json.loads(props)
    except (TypeError, ValueError):
        return (None, None, None)
    if not isinstance(d, dict):
        return (None, None, None)
    sig = d.get("signature")
    ret = d.get("return_type")
    pc = d.get("param_count")
    return (
        sig if isinstance(sig, str) else None,
        ret if isinstance(ret, str) else None,
        pc if isinstance(pc, int) and not isinstance(pc, bool) else None,
    )


def _etl_symbols(
    dst: sqlite3.Connection,
    src: sqlite3.Connection,
    hasher: _ContentHasher,
    project: str,
    ns: str,
    repo: Path,
    exclude: excludes.ExcludeFilter | None = None,
):
    rows = src.execute(
        "SELECT id, label, name, qualified_name, file_path, start_line, end_line, properties"
        " FROM nodes WHERE project = ?",
        (project,),
    ).fetchall()
    symbol_rows = []
    fid_by_id: dict[int, str] = {}
    file_by_id: dict[int, str] = {}
    # X22 件 B：排除面——rel 命中用户 glob 的节点不装载（早退先于
    # definition_hash 盘 I/O，排除大文件面本身就是性能收益）；
    # 空 rel（Project/Folder 等合成节点）无文件面不参与排除。
    # excluded_ids：exclude=None 时恒 None（面零变化），激活时为集合
    # （可空——激活但零命中仍走 excluded_* 计数面）。
    excluded_ids: set[int] | None = set() if exclude is not None else None
    # M1: rows sharing (project, qualified_name) collide with the symbols
    # UNIQUE constraint; INSERT OR REPLACE drops the earlier fid's row, so
    # track those replaced fids to cascade-delete their edges below.
    # Transaction boundary (ruled 2026-11-03): guaranteed by the whole build
    # running on the exclusive temp db with a single commit at the end of
    # run_etl - symbols and edges are already in one transaction; do NOT add
    # an explicit BEGIN here (it would mean switching isolation levels for
    # nominal compliance and new risk).
    # Cascade scope (ruled 2026-11-03): edges plus the edge-family tables
    # (usage_hints / test_linkage / history_coupling / findings_p2) - they
    # reference symbols the same way; do NOT narrow it to the edges table.
    replaced: set[str] = set()
    surviving: dict[tuple[str, str], str] = {}
    for r in rows:
        node_id, label, name, qn, file_path, start_line, end_line, props = r
        rel = _norm(file_path)
        if exclude is not None and rel and exclude.match(rel):
            excluded_ids.add(node_id)
            continue
        content_hash = hasher.definition_hash(rel, start_line, end_line)
        # #262：qn 重锚 ns（CBM 前缀剥离），fid/symbols.project 全锚 ns
        qn_ns = anchor_qn(qn or name, project, ns)
        fid = cast_fid(ns, qn_ns, content_hash)
        fid_by_id[node_id] = fid
        file_by_id[node_id] = rel
        key = (ns, qn_ns)
        prev = surviving.get(key)
        if prev is not None and prev != fid:
            replaced.add(prev)
        surviving[key] = fid
        sig, ret_type, param_count = _extract_signature(props)
        symbol_rows.append(
            (
                fid,
                ns,
                qn_ns,
                label,
                name,
                rel,
                start_line,
                end_line,
                content_hash,
                props,
                sig,
                ret_type,
                param_count,
            )
        )
    dst.executemany(
        "INSERT OR REPLACE INTO symbols (fid, project, qualified_name, label, name, file_path,"
        " start_line, end_line, content_hash, properties_json, signature, return_type, param_count)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        symbol_rows,
    )
    # F1 (fid identity ledger): record every fid ever seen (fid -> qn/file) so
    # drifted curate artifacts can be relocated later (curate.drift_report).
    # INSERT OR IGNORE keeps first_seen_at stable and growth bounded by real
    # content churn; survives etl via OWNED_TABLES snapshot/restore.
    now = _now()
    dst.executemany(
        "INSERT OR IGNORE INTO fid_ledger (fid, project, qualified_name, file_path, first_seen_at)"
        " VALUES (?,?,?,?,?)",
        [(r[0], r[1], r[2], r[5], now) for r in symbol_rows],
    )
    return fid_by_id, file_by_id, replaced, excluded_ids


def _etl_edges(
    dst: sqlite3.Connection,
    src: sqlite3.Connection,
    project: str,
    fid_by_id: dict[int, str],
    file_by_id: dict[int, str],
    replaced: set[str],
    excluded_ids: set[int] | None = None,
) -> dict:
    stats: dict[str, int] = {
        "edges": 0,
        "usage_hints": 0,
        "history_coupling": 0,
        "test_linkage_cbm": 0,
        "test_linkage_js_ts": 0,
        "test_linkage_rust": 0,
        "findings_p2": 0,
        "dangling_edges": 0,
    }
    # X22 件 B：excluded_edges 只在排除激活时出现（None=旧面字节不变）；
    # 命中排除的端点整边归 excluded（先于 dangling 判定——被排除的缺失
    # 不是悬挂，语义分开计数）。
    if excluded_ids is not None:
        stats["excluded_edges"] = 0
    # #296 M1 级联计数：被替换符号的边随符号消亡原先静默无计数（边数骤降
    # 无解释）；replaced 非空才出键（零场景面零变化，excluded_* 同款纪律）
    if replaced:
        stats["replaced_cascade_edges"] = 0

    edge_rows = []
    usage_rows = []
    history_rows = []
    tests_rows = []
    findings_rows = []
    seen_js_ts: set[tuple[str, str]] = set()
    seen_rust: set[tuple[str, str]] = set()

    for r in src.execute(
        "SELECT source_id, target_id, type, properties FROM edges WHERE project = ?", (project,)
    ):
        src_id, dst_id, etype, props_raw = r
        if excluded_ids and (src_id in excluded_ids or dst_id in excluded_ids):
            stats["excluded_edges"] += 1
            continue
        src_fid = fid_by_id.get(src_id)
        dst_fid = fid_by_id.get(dst_id)
        if not src_fid or not dst_fid:
            stats["dangling_edges"] += 1
            continue
        if src_fid in replaced or dst_fid in replaced:
            # M1 cascade: an edge of a replaced (re-indexed) symbol dies with it.
            stats["replaced_cascade_edges"] += 1
            continue
        props = _decode_props(props_raw)
        table, level = ev.route_edge(etype, props.get("strategy"), props.get("confidence"))

        if table == "findings_p2":
            payload = _similar_to_payload(props)
            findings_rows.append((src_fid, dst_fid, payload))
        elif table == "history_coupling":
            history_rows.append((src_fid, dst_fid, props_raw))
        elif table == "test_linkage":
            if testsig.is_synthetic_path(file_by_id.get(dst_id, "")):
                continue
            tests_rows.append((src_fid, dst_fid, "cbm", props_raw))
        elif table == "usage_hints":
            usage_rows.append((src_fid, dst_fid, props_raw))
        else:
            conf = props.get("confidence")
            edge_rows.append(
                (
                    src_fid,
                    dst_fid,
                    etype,
                    level,
                    props.get("strategy"),
                    conf,
                    props.get("line"),
                    props_raw,
                    # BB1 (#205): CALLS-family edges carry the resolution
                    # label; every other edge type stays NULL (not applicable).
                    ev.resolution_label(conf) if etype in ev.CALL_EDGE_TYPES else None,
                )
            )

        if etype in ("CALLS", "USAGE"):
            src_file = file_by_id.get(src_id, "")
            dst_file = file_by_id.get(dst_id, "")
            if testsig.should_self_build_tests(src_file, dst_file):
                key = (src_fid, dst_fid)
                if key not in seen_js_ts:
                    seen_js_ts.add(key)
                    tests_rows.append((src_fid, dst_fid, "etl-js-ts", props_raw))
            elif testsig.should_self_build_tests_rust(src_file, dst_file):
                key = (src_fid, dst_fid)
                if key not in seen_rust:
                    seen_rust.add(key)
                    tests_rows.append((src_fid, dst_fid, "etl-rust", props_raw))

    # M1: delete any edge touching a replaced symbol before re-inserting, in
    # the same transaction as the symbol REPLACE above.
    for fid in replaced:
        dst.execute("DELETE FROM edges WHERE src_fid = ? OR dst_fid = ?", (fid, fid))
    dst.executemany(
        "INSERT INTO edges (src_fid, dst_fid, type, evidence, strategy, confidence, line, properties_json, resolution_label)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        edge_rows,
    )
    dst.executemany("INSERT INTO usage_hints (src_fid, dst_fid, properties_json) VALUES (?,?,?)", usage_rows)
    dst.executemany("INSERT INTO history_coupling (src_fid, dst_fid, properties_json) VALUES (?,?,?)", history_rows)
    dst.executemany("INSERT INTO test_linkage (test_fid, target_fid, source, properties_json) VALUES (?,?,?,?)", tests_rows)
    # #139 覆盖面：similar_to findings 去规范化锚点位置（file_path/start_line/
    # end_line 取锚点符号行）——渲染层行级跳转依赖；INSERT..SELECT 与符号行
    # 同源（符号已先于本函数入库，fid 经 fid_by_id 必命中）
    dst.executemany(
        "INSERT INTO findings (pathology, kind, source, anchor_fid, related_fid,"
        " file_path, start_line, end_line, payload_json)"
        " SELECT 'P2', 'similar_to', 'etl', ?, ?, s.file_path, s.start_line,"
        " s.end_line, ? FROM symbols s WHERE s.fid = ?",
        [(a, b, p, a) for a, b, p in findings_rows],
    )

    stats["edges"] = len(edge_rows)
    stats["usage_hints"] = len(usage_rows)
    stats["history_coupling"] = len(history_rows)
    stats["test_linkage_cbm"] = sum(1 for r in tests_rows if r[2] == "cbm")
    stats["test_linkage_js_ts"] = sum(1 for r in tests_rows if r[2] == "etl-js-ts")
    stats["test_linkage_rust"] = sum(1 for r in tests_rows if r[2] == "etl-rust")
    stats["findings_p2"] = len(findings_rows)
    return stats


def orphan_edge_count(con: sqlite3.Connection) -> int:
    """Read-only integrity check (M1): edges whose src/dst no longer resolve
    to a symbol. With the file-level cascade this must be 0."""
    return con.execute(
        "SELECT COUNT(*) FROM edges e"
        " WHERE NOT EXISTS (SELECT 1 FROM symbols s WHERE s.fid = e.src_fid)"
        "    OR NOT EXISTS (SELECT 1 FROM symbols s WHERE s.fid = e.dst_fid)"
    ).fetchone()[0]


def _etl_coverage(dst: sqlite3.Connection, src: sqlite3.Connection, project: str) -> dict:
    out = []
    rows = src.execute(
        "SELECT rel_path, kind, detail FROM index_coverage WHERE project = ?", (project,)
    ).fetchall()
    for r in rows:
        out.append((_norm(r[0]), r[1], r[2]))
    dst.executemany("INSERT OR REPLACE INTO coverage_gaps (file_path, kind, detail) VALUES (?,?,?)", out)

    hash_rows = []
    for r in src.execute(
        "SELECT rel_path, sha256 FROM file_hashes WHERE project = ?", (project,)
    ).fetchall():
        hash_rows.append((_norm(r[0]), r[1]))
    dst.executemany("INSERT OR REPLACE INTO file_hashes (file_path, hash) VALUES (?,?)", hash_rows)
    return {"coverage_gaps": len(out), "file_hashes": len(hash_rows)}


# P-1（跨项目实测 10/15 项目命中）：产物噪音启发式——生成物/构建产物/压缩库
# 常占索引符号 50%-98%（archify 生成 HTML 页、docs/_build、*.min.js、site/
# web 双轨入库），是 similar_to 噪音与假热点的主体。只提示（hints 写
# .vrp/artifact-hints.json）绝不自动排除：排除决策留给用户，数据保持原样。
ARTIFACT_DIR_SEGMENTS = frozenset({"_build", "dist", "build", "site", "coverage"})
MINIFIED_SUFFIXES = (".min.js", ".min.css", ".min.mjs")
DENSE_FILE_MIN_SYMBOLS = 200
DENSE_FILE_MAX_LINE = 20
UNIFORM_HTML_MIN_FILES = 5
UNIFORM_HTML_MIN_SYMBOLS = 20
ARTIFACT_HINT_CAP = 20


def detect_artifact_noise(con: sqlite3.Connection) -> dict:
    """P-1 产物噪音提示（heuristic hints，非裁决，不排除任何数据）。

    四类独立规则（每类各自成 hint）：
    1. artifact_dir_name   路径含构建产物目录段（_build/dist/build/site/
                           coverage，按匹配段子树聚合）
    2. minified_or_dense   .min.js/.min.css/.min.mjs 命名，或 ≥200 符号挤在
                           ≤20 行（压缩/生成代码签名）
    3. uniform_html_pages  目录内 ≥5 个 HTML 文件符号数全等且 ≥20（生成页
                           签名，如 archify 358×N viewer 页）
    4. same_hash_copies    逐字节相同的多路径入库副本（file_hashes 重复
                           hash，单一聚合 hint + 代表例）

    已知局限（诚实边界）：单行超长的 minified 检测需逐文件读内容，成本不
    成比例，不做——仅靠命名与行密度近似。
    """
    total = con.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
    if total == 0:
        return {"total_symbols": 0, "indexed_files": 0, "hints": []}

    rows = con.execute(
        "SELECT file_path, COUNT(*), MAX(start_line) FROM symbols"
        " WHERE file_path != '' AND file_path NOT GLOB '<*' AND file_path NOT GLOB '>*'"
        " GROUP BY file_path"
    ).fetchall()

    def share(n: int) -> float:
        return round(100.0 * n / total, 1)

    hints: list[dict] = []

    # 1) 构建产物目录段（子树聚合：site/ 覆盖 site/2020/01/... 深层页）
    subtree: dict[str, dict] = {}
    for fpath, n, _ml in rows:
        segs = _norm(fpath).split("/")
        hit = next((i for i, seg in enumerate(segs[:-1]) if seg in ARTIFACT_DIR_SEGMENTS), None)
        if hit is None:
            continue
        prefix = "/".join(segs[: hit + 1])
        entry = subtree.setdefault(prefix, {"files": 0, "symbols": 0})
        entry["files"] += 1
        entry["symbols"] += n
    for d, entry in sorted(subtree.items(), key=lambda kv: -kv[1]["symbols"])[:ARTIFACT_HINT_CAP]:
        hints.append(
            {
                "kind": "artifact_dir_name",
                "dir": d,
                "files": entry["files"],
                "symbols": entry["symbols"],
                "symbol_share_pct": share(entry["symbols"]),
                "note": "build-output directory name - likely generated content indexed as code;"
                " consider excluding from the index",
            }
        )

    # 2) minified / dense 文件（按直接父目录聚合）
    dense: dict[str, dict] = {}
    for fpath, n, ml in rows:
        norm = _norm(fpath)
        is_min = norm.lower().endswith(MINIFIED_SUFFIXES)
        is_dense = ml is not None and n >= DENSE_FILE_MIN_SYMBOLS and ml <= DENSE_FILE_MAX_LINE
        if not (is_min or is_dense):
            continue
        d = norm.rsplit("/", 1)[0] if "/" in norm else "."
        entry = dense.setdefault(d, {"files": 0, "symbols": 0, "examples": []})
        entry["files"] += 1
        entry["symbols"] += n
        if len(entry["examples"]) < 5:
            entry["examples"].append(norm.rsplit("/", 1)[-1])
    for d, entry in sorted(dense.items(), key=lambda kv: -kv[1]["symbols"])[:ARTIFACT_HINT_CAP]:
        hints.append(
            {
                "kind": "minified_or_dense_files",
                "dir": d,
                "files": entry["files"],
                "symbols": entry["symbols"],
                "symbol_share_pct": share(entry["symbols"]),
                "examples": entry["examples"],
                "note": "minified naming or 200+ symbols within 20 lines - bundled/generated code,"
                " weak signal for structural analysis",
            }
        )

    # 3) uniform HTML 生成页签名
    html_counts: dict[str, list[int]] = {}
    for fpath, n, _ml in rows:
        norm = _norm(fpath)
        if not norm.lower().endswith((".html", ".htm")):
            continue
        d = norm.rsplit("/", 1)[0] if "/" in norm else "."
        html_counts.setdefault(d, []).append(n)
    for d, counts in sorted(html_counts.items()):
        if len(counts) < UNIFORM_HTML_MIN_FILES or len(set(counts)) != 1:
            continue
        per_file = counts[0]
        if per_file < UNIFORM_HTML_MIN_SYMBOLS:
            continue
        hints.append(
            {
                "kind": "uniform_html_pages",
                "dir": d,
                "files": len(counts),
                "symbols_per_file": per_file,
                "symbols": len(counts) * per_file,
                "symbol_share_pct": share(len(counts) * per_file),
                "note": "multiple HTML pages with identical symbol counts - generated page"
                " signature (report/viewer output)",
            }
        )

    # 4) 同 hash 副本（单一聚合 hint + 代表例）
    dup = con.execute(
        "SELECT COUNT(*), COALESCE(SUM(c), 0) FROM"
        " (SELECT COUNT(*) AS c FROM file_hashes WHERE hash != '' GROUP BY hash HAVING COUNT(*) > 1)"
    ).fetchone()
    dup_clusters, dup_files = int(dup[0]), int(dup[1])
    if dup_clusters:
        examples = []
        for (h,) in con.execute(
            "SELECT hash FROM file_hashes WHERE hash != '' GROUP BY hash HAVING COUNT(*) > 1"
            " ORDER BY COUNT(*) DESC LIMIT 3"
        ):
            paths = [
                r[0]
                for r in con.execute(
                    "SELECT file_path FROM file_hashes WHERE hash = ? ORDER BY file_path LIMIT 2", (h,)
                )
            ]
            if len(paths) == 2:
                examples.append(paths)
        hints.append(
            {
                "kind": "same_hash_copies",
                "clusters": dup_clusters,
                "files": dup_files,
                "examples": examples,
                "note": "byte-identical file copies committed at multiple paths"
                " (double-tracked output)",
            }
        )

    return {"total_symbols": total, "indexed_files": len(rows), "hints": hints}


def _write_meta(dst: sqlite3.Connection, cbm_name: str, store_meta: dict, repo: Path, stats: dict):
    meta = {
        "vrp_version": __version__,
        "etl_at": _now(),
        "repo": str(repo),
        "cbm_project": cbm_name,
        "cbm_db_uid": store_meta.get("db_uid", ""),
        "cbm_mutation_gen": store_meta.get("mutation_gen", ""),
        "cbm_version": s1_cbm.cbm_version() or "",  # #144 A 件：CBM 版本溯源（exe 缺失→空串诚实）
        "git_head": current_git_head(repo),
        "facts_schema": "1",
    }
    for key, value in stats.items():
        if not key.startswith("_"):
            meta[f"count_{key}"] = str(value)
    dst.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)", list(meta.items()))

"""#269 B6-4' 件 D：四方对账 vrp crosswise（D4a 中立格式，设计稿-B6 已批）。

静态↔动态互证聚合读面（只读对账，不回写 findings/评分——观测证据不改静态
结论红线；评分加权是消费方读两表自算，非静态面污染）：

- 面一 findings×runtime_logs：module×level 四象限（logs_mod 既有面复用，
      both=双高优先处置/dynamic_only=静态盲区痛/static_quiet=候选未发生）。
- 面二 edges×runtime_calls：观测对 vs 静态 SLICE_EDGE_TYPES 边三分类
      （agreed/observed_only/static_only——读面重算，traces 摄取收据同型）。
- 面三 findings×case_index：外部确认案卷（D4a 中立格式）file+line 邻域
      join——corroborated（候选被案卷佐证）/ unmatched（案有实证 VRP 静态
      漏检 = **静态 recall 诚实测量**）/ findings_corroborated（被佐证候选数）。
- 面四（GMH 尺 FIXED 消解对账）GMH 侧冻结待解禁（D6），本面不进通用命令
      （GMH 格式知识零进 VRP——D2 红线）。

案卷输入：{"cases": [{"id", "file", "line", "severity", "summary"}], "label"}
——per label 整批替换（logs/traces 同型幂等）；跨 etl 经 OWNED_TABLES
快照回灌存续；形状违例整文件拒绝（诚实失败优于部分采信）；file 由生产者
归一为仓相对 posix 路径（与 findings.file_path 同约定，join 精确匹配无改写）。

红线：纯 stdlib；互证面只读（case_index 摄取是唯一写面且不触 findings）；
陈旧库缺表优雅零面（sqlite_master 探测——runtime_logs_report 同型）。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .curate import SLICE_EDGE_TYPES
from . import logs as logs_mod

DEFAULT_LABEL = "unlabeled"
CASE_LINE_RADIUS = 3
SAMPLE_CAP = 20


def _table_present(con: sqlite3.Connection, name: str) -> bool:
    return (
        con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
        is not None
    )


# ---------- 案卷摄取（唯一写面） ----------


def _load_cases_file(file_path: Path) -> dict:
    """读案卷中立 JSON；形状守卫（cases 数组 + 可选 label）。"""
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"crosswise: {file_path} is not valid JSON: {exc}")
    if not isinstance(raw, dict):
        raise SystemExit(f"crosswise: {file_path} must be a JSON object with a 'cases' array")
    cases = raw.get("cases")
    if not isinstance(cases, list):
        raise SystemExit(f"crosswise: {file_path} 'cases' must be an array")
    label = raw.get("label")
    if label is not None and not isinstance(label, str):
        raise SystemExit(f"crosswise: {file_path} 'label' must be a string")
    return {"cases": cases, "label": label}


def _norm_cases(cases: list) -> list[tuple[str, str, int, str, str]]:
    """cases 数组 → (case_id, file, line, severity, summary) 行；形状违例整文件拒绝。"""
    rows: list[tuple[str, str, int, str, str]] = []
    for i, case in enumerate(cases):
        if not isinstance(case, dict):
            raise SystemExit(f"crosswise: cases[{i}] must be an object")
        cid = case.get("id")
        if not isinstance(cid, str) or not cid:
            raise SystemExit(f"crosswise: cases[{i}] 'id' must be a non-empty string")
        file = case.get("file")
        if not isinstance(file, str) or not file:
            raise SystemExit(f"crosswise: cases[{i}] 'file' must be a non-empty string")
        line = case.get("line")
        if isinstance(line, bool) or not isinstance(line, int):
            raise SystemExit(f"crosswise: cases[{i}] 'line' must be an integer")
        severity = case.get("severity", "")
        if not isinstance(severity, str):
            raise SystemExit(f"crosswise: cases[{i}] 'severity' must be a string")
        summary = case.get("summary", "")
        if not isinstance(summary, str):
            raise SystemExit(f"crosswise: cases[{i}] 'summary' must be a string")
        rows.append((cid, file, line, severity, summary))
    return rows


def ingest_cases(con: sqlite3.Connection, file_path: Path, label: str | None = None) -> dict:
    """导入案卷中立 JSON → case_index（per label 整批替换）+ 摄取收据。

    label 优先级：CLI 参数 > 文件 'label' 字段 > "unlabeled"（logs/traces 同默认）。
    """
    file_path = Path(file_path)
    if not file_path.is_file():
        raise SystemExit(f"crosswise: file not found: {file_path}")
    payload = _load_cases_file(file_path)
    run_label = label or payload["label"] or DEFAULT_LABEL
    rows = _norm_cases(payload["cases"])
    con.execute("DELETE FROM case_index WHERE label = ?", (run_label,))
    con.executemany(
        "INSERT INTO case_index (label, case_id, file, line, severity, summary)"
        " VALUES (?,?,?,?,?,?)",
        [(run_label, cid, file, line, severity, summary) for cid, file, line, severity, summary in rows],
    )
    con.commit()
    return {
        "ok": True,
        "label": run_label,
        "file": str(file_path),
        "cases": len(rows),
        "note": "external confirmed-case index ingested (neutral format, per-label"
        " whole-run replace); joined read-only against findings in crosswise report -"
        " never written back (static analysis body red line)",
    }


# ---------- 读面：三面聚合 ----------


def _calls_three_way(con: sqlite3.Connection) -> dict:
    """面二：edges（SLICE_EDGE_TYPES）× runtime_calls 三分类（读面重算）。"""
    if not _table_present(con, "runtime_calls"):
        return {
            "labels": [],
            "observed_pairs": 0,
            "unresolved_pairs": 0,
            "agreed": 0,
            "observed_only": 0,
            "static_only": 0,
            "static_pairs_total": 0,
            "note": "runtime_calls table not present - rebuild facts.db (vrp run)"
            " or ingest 'vrp traces' first",
        }
    marks = ",".join("?" * len(SLICE_EDGE_TYPES))
    static_fid_pairs = {
        (src, dst)
        for src, dst in con.execute(
            f"SELECT DISTINCT src_fid, dst_fid FROM edges WHERE type IN ({marks})",
            SLICE_EDGE_TYPES,
        )
    }
    observed_qn_pairs = {
        (caller, callee)
        for caller, callee in con.execute("SELECT DISTINCT caller_qn, callee_qn FROM runtime_calls")
    }
    fid_of: dict[str, str | None] = {}
    observed_fid_pairs: set[tuple[str, str]] = set()
    unresolved = 0
    for caller_qn, callee_qn in observed_qn_pairs:
        for qn in (caller_qn, callee_qn):
            if qn not in fid_of:
                row = con.execute(
                    "SELECT fid FROM symbols WHERE qualified_name = ? ORDER BY fid LIMIT 1",
                    (qn,),
                ).fetchone()
                fid_of[qn] = row[0] if row else None
        caller_fid, callee_fid = fid_of[caller_qn], fid_of[callee_qn]
        if caller_fid is None or callee_fid is None:
            unresolved += 1
            continue
        observed_fid_pairs.add((caller_fid, callee_fid))
    agreed = observed_fid_pairs & static_fid_pairs
    observed_only = observed_fid_pairs - static_fid_pairs
    static_only = static_fid_pairs - observed_fid_pairs
    labels = [
        row[0]
        for row in con.execute("SELECT DISTINCT label FROM runtime_calls ORDER BY label")
    ]
    return {
        "labels": labels,
        "observed_pairs": len(observed_fid_pairs),
        "unresolved_pairs": unresolved,
        "agreed": len(agreed),
        "observed_only": len(observed_only),
        "static_only": len(static_only),
        "static_pairs_total": len(static_fid_pairs),
        "note": "edges x runtime_calls three-way (read-face recompute): observed_only ="
        " dynamic paths static analysis missed (xcheck ca_only-type signal);"
        " static_only = statically possible never observed",
    }


def _cases_vs_findings(con: sqlite3.Connection) -> dict:
    """面三：case_index × findings file+line 邻域 join（±CASE_LINE_RADIUS）。"""
    if not _table_present(con, "case_index"):
        return {
            "labels": [],
            "cases_total": 0,
            "corroborated": 0,
            "unmatched": 0,
            "corroborated_sample": [],
            "unmatched_sample": [],
            "findings_total": 0,
            "findings_corroborated": 0,
            "line_radius": CASE_LINE_RADIUS,
            "note": "case_index table not present - rebuild facts.db (vrp run)"
            " or ingest 'vrp crosswise --cases' first",
        }
    case_rows = con.execute(
        "SELECT label, case_id, file, line, severity, summary FROM case_index ORDER BY label, case_id"
    ).fetchall()
    findings_by_file: dict[str, list[tuple[int, int, str, str, int]]] = {}
    findings_total = 0
    for fid, path, start, end, pathology, kind in con.execute(
        "SELECT id, file_path, start_line, end_line, pathology, kind FROM findings"
        " WHERE file_path IS NOT NULL"
    ):
        findings_by_file.setdefault(path, []).append((start, end, pathology, kind, fid))
        findings_total += 1
    corroborated: list[dict] = []
    unmatched: list[dict] = []
    findings_hit: set[int] = set()
    for label, cid, file, line, severity, summary in case_rows:
        hits = [
            (start, end, pathology, kind, fid)
            for (start, end, pathology, kind, fid) in findings_by_file.get(file, [])
            if start - CASE_LINE_RADIUS <= line <= end + CASE_LINE_RADIUS
        ]
        if hits:
            for hit in hits:
                findings_hit.add(hit[4])
            corroborated.append(
                {
                    "id": cid,
                    "label": label,
                    "file": file,
                    "line": line,
                    "severity": severity,
                    "summary": summary,
                    "matched_findings": len(hits),
                }
            )
        else:
            unmatched.append(
                {
                    "id": cid,
                    "label": label,
                    "file": file,
                    "line": line,
                    "severity": severity,
                    "summary": summary,
                }
            )
    return {
        "labels": sorted({row[0] for row in case_rows}),
        "cases_total": len(case_rows),
        "corroborated": len(corroborated),
        "unmatched": len(unmatched),
        "corroborated_sample": corroborated[:SAMPLE_CAP],
        "unmatched_sample": unmatched[:SAMPLE_CAP],
        "findings_total": findings_total,
        "findings_corroborated": len(findings_hit),
        "line_radius": CASE_LINE_RADIUS,
        "note": "cases x findings file+line neighborhood join (radius +/-N lines):"
        " unmatched = externally confirmed issues with no static finding nearby"
        " (static recall measurement - the analyzer's honest self-check);"
        " corroborated = candidates backed by external cases",
    }


def crosswise_report(con: sqlite3.Connection) -> dict:
    """四方对账聚合读面（只读）：logs 四象限 + calls 三分类 + cases 邻域 join。"""
    return {
        "ok": True,
        "logs": logs_mod.runtime_logs_report(con),
        "calls": _calls_three_way(con),
        "cases": _cases_vs_findings(con),
        "note": "crosswise reconciliation (read-only aggregate): findings x runtime_logs"
        " quadrants + edges x runtime_calls three-way + findings x external case"
        " index (file+line neighborhood); never writes back findings or scores -"
        " observation evidence does not alter static conclusions",
    }

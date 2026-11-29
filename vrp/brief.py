"""T12（#254，构想v12）：executive summary 一页纸——非技术干系人汇报面。

dossier/report 面的技术消费者是 vibe 开发者；本模块是同一 facts.db 的
非技术翻译层：技术债量化（findings 按病理类聚合计数+密度）、风险集中度
（top 文件占比）、治理在册（curate 在役/事务审计计数）、趋势箭头
（runtime_evidence 'brief' 历史快照对比——首跑诚实无趋势，复跑出箭头；
findings 是当前快照无历史，趋势数据源=本模块自记的快照序列）。

红线：纯读面+一列 append-only 历史（runtime_evidence caller_key='brief'，
审计语义 append 正确——不 DELETE 旧快照，趋势=对比最近一次）；零 schema
迁移；措辞纪律——"candidates not confirmed defects"（findings 是自动检查
候选，确认与处置全走人工复核/事务闸门，一页纸只量化不加判断）。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

HISTORY_KEY = "brief"

TOP_FILES_LIMIT = 5

# 非技术短标签（render.PATHOLOGY_LEGEND 同源意译——短语版；覆盖 S2 检测器
# 病理全集，消费面是汇报措辞不是检测语义）
BRIEF_LABELS: dict[str, str] = {
    "P1": "debug leftovers",
    "P2": "duplicated logic",
    "P3": "swallowed errors / debris",
    "P4": "dead code (unused)",
    "P5": "security risk candidates",
    "P8": "weak test spots",
    "P9": "architecture violations",
}


def _meta(con: sqlite3.Connection) -> dict:
    return dict(con.execute("SELECT key, value FROM meta"))


def _findings_by_pathology(con: sqlite3.Connection) -> dict[str, int]:
    rows = con.execute(
        "SELECT pathology, COUNT(*) FROM findings GROUP BY pathology ORDER BY pathology"
    ).fetchall()
    return {code: count for code, count in rows}


def _top_files(con: sqlite3.Connection, total: int) -> list[dict]:
    """风险集中度：top 文件计数（file_path 空的行不参与——合成/无路径候选）。"""
    rows = con.execute(
        "SELECT file_path, COUNT(*) AS n FROM findings"
        " WHERE file_path IS NOT NULL AND file_path != ''"
        " GROUP BY file_path ORDER BY n DESC, file_path ASC LIMIT ?",
        (TOP_FILES_LIMIT,),
    ).fetchall()
    out: list[dict] = []
    for path, count in rows:
        share = round(count * 100 / total, 1) if total else 0.0
        out.append({"file": path, "findings": count, "share_pct": share})
    return out


def _governance(con: sqlite3.Connection) -> dict:
    slices_active = con.execute(
        "SELECT COUNT(*) FROM slices WHERE status = 'active'"
    ).fetchone()[0]
    structure_active = con.execute(
        "SELECT COUNT(*) FROM structure WHERE status = 'active'"
    ).fetchone()[0]
    tx_total = con.execute("SELECT COUNT(DISTINCT tid) FROM transactions").fetchone()[0]
    tx_committed = con.execute(
        "SELECT COUNT(DISTINCT tid) FROM transactions WHERE status = 'committed'"
    ).fetchone()[0]
    tx_rolled_back = con.execute(
        "SELECT COUNT(DISTINCT tid) FROM transactions WHERE status = 'rolled_back'"
    ).fetchone()[0]
    last_activity = con.execute(
        "SELECT MAX(created_at) FROM transactions"
    ).fetchone()[0]
    return {
        "slices_active": slices_active,
        "structure_active": structure_active,
        "transactions_total": tx_total,
        "transactions_committed": tx_committed,
        "transactions_rolled_back": tx_rolled_back,
        "last_activity": last_activity,
    }


def _previous_snapshot(con: sqlite3.Connection) -> dict | None:
    """最近一次 brief 快照（趋势对比基线）；无历史→None（首跑诚实无趋势）。"""
    row = con.execute(
        "SELECT payload_json FROM runtime_evidence WHERE caller_key = ?"
        " ORDER BY id DESC LIMIT 1",
        (HISTORY_KEY,),
    ).fetchone()
    if row is None:
        return None
    try:
        data = json.loads(row[0])
    except (json.JSONDecodeError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _direction(delta: int) -> str:
    if delta > 0:
        return "rising"
    if delta < 0:
        return "falling"
    return "flat"


def _trend(per_path: dict[str, int], total: int, prev: dict | None) -> dict:
    if prev is None:
        return {
            "available": False,
            "note": "first brief run - trend arrows appear after the next run",
        }
    before_total = prev.get("total")
    before_by_path = prev.get("by_pathology")
    if not isinstance(before_total, int) or not isinstance(before_by_path, dict):
        return {
            "available": False,
            "note": "previous brief snapshot unreadable - trend resets here",
        }
    deltas: dict[str, int] = {}
    for code, count in per_path.items():
        deltas[code] = count - int(before_by_path.get(code, 0) or 0)
    for code, before in before_by_path.items():
        if code not in deltas:
            try:
                deltas[code] = -int(before or 0)
            except (TypeError, ValueError):
                continue
    delta_total = total - before_total
    return {
        "available": True,
        "delta_total": delta_total,
        "direction": _direction(delta_total),
        "by_pathology": {
            code: {"delta": delta, "direction": _direction(delta)}
            for code, delta in sorted(deltas.items())
        },
    }


def _record_snapshot(con: sqlite3.Connection, per_path: dict[str, int], total: int) -> None:
    """当前快照 append 进 runtime_evidence（审计语义：append-only 不清旧）。"""
    payload = json.dumps(
        {"total": total, "by_pathology": per_path}, sort_keys=True, ensure_ascii=False
    )
    con.execute(
        "INSERT INTO runtime_evidence (caller_key, callee_key, payload_json)"
        " VALUES (?,?,?)",
        (HISTORY_KEY, HISTORY_KEY, payload),
    )
    con.commit()


def run_brief(con: sqlite3.Connection, repo: Path) -> dict:
    """组装一页纸数据+落趋势快照（读全库+append 一列历史）。"""
    meta = _meta(con)
    per_path = _findings_by_pathology(con)
    total = sum(per_path.values())
    symbols = con.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
    edges = con.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
    files = 0
    files_meta = meta.get("count_file_state")
    if files_meta and files_meta.isdigit():
        files = int(files_meta)
    if not files:
        # meta 缺席（非 etl 产库/测试夹具）→ symbols 去重文件数兜底
        files = con.execute("SELECT COUNT(DISTINCT file_path) FROM symbols").fetchone()[0]
    density = round(total * 1000 / symbols) if symbols else (0 if total == 0 else None)

    prev = _previous_snapshot(con)
    trend = _trend(per_path, total, prev)

    git_head = str(meta.get("git_head", "") or "")
    result = {
        "repo": str(meta.get("cbm_project", "") or repo.name),
        "git_head": git_head[:7],
        "etl_at": meta.get("etl_at"),
        "codebase": {"symbols": symbols, "edges": edges, "files": files},
        "debt": {
            "by_pathology": per_path,
            "total": total,
            "per_1000_symbols": density,
        },
        "risk": {"top_files": _top_files(con, total)},
        "governance": _governance(con),
        "trend": trend,
    }
    _record_snapshot(con, per_path, total)
    return result

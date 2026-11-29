"""L13 vrp repair: facts.db 损坏诊断 + 指导性重建（坑驱动，批量授权 #250 入列）。

规格（构想v11 L13）：诊断序列学 sqlite3 权威（integrity_check -> schema
对账 -> 逐表 count 定位损坏），向导造（诊断结论 + --rebuild 执行臂）。
关键事实：facts.db 可全量重建（ETL 幂等，run_etl full 路径 tmp 库构建 +
原子换库），repair 因此是**诊断 + 指导重建**而非修数据。

缺口实证（本模块存在的理由）：既有 `vrp etl --full` 的 snapshot_owned
逐表只捕 OperationalError——malformed 类损坏抛 DatabaseError 使全量
重建直接炸在快照步；损坏库上没有任何逃生通道。本模块补容损面：

- diagnose（只读）：openable（sqlite_master 可查）-> PRAGMA
  integrity_check -> schema 对账（facts_schema.sql 表全集 vs 实存）->
  逐表 count（损坏定位：哪张表读不出）-> meta etl_at 存在性。
  verdict: healthy / degraded / unreadable / missing；issues 带可执行
  指引（下一步命令）；rc 语义同健康检查：0=healthy，1=有问题。
- rebuild（--rebuild 执行臂）：备份（facts.db.repair-<UTC>.bak，
  -wal/-shm 伴随改名，坏原件留档取证）-> 容损抢救 OWNED_TABLES
  （逐表 try/except DatabaseError，读得出的表抢救、读不出的诚实进
  unsalvageable）-> run_etl full 重建（公共路径，不重造）->
  restore_owned 回植抢救行 -> 第二遍 run_etl full（F2 复验关
  "fake active" 窗 + 干净重导出；两遍全量是有意为之：恢复态复验走
  生产代码路径，不在 repair 里另造 revalidate）。rc: 0=术后 healthy，
  1=否则。

诚实边界：CBM 索引是重建的上游真值——repair --rebuild 需要既有索引
（缺则 run_etl 抛 FileNotFoundError，CLI error 面 rc=1）；损坏到读不出
的 owned 表不伪造恢复（unsalvageable 记账 + .bak 留档）。
"""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

from . import dbpath, etl

# 期望表全集单源=facts_schema.sql（建表语句扫描）；tuple 冻结（模块级
# 可变容器守卫）。sqlite_sequence 等 sqlite 内部件不在建表语句里，天然
# 不进对账面。
EXPECTED_TABLES: tuple[str, ...] = tuple(
    re.findall(
        r"CREATE TABLE IF NOT EXISTS ([a-z_]+)",
        etl.SCHEMA_PATH.read_text(encoding="utf-8"),
    )
)


def _utc_stamp() -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


def diagnose(repo: Path) -> dict:
    """L13 诊断序列（只读）。返回 verdict/issues/tables/missing_tables。"""
    facts = repo / ".vrp" / "facts.db"
    result: dict = {
        "facts_db": str(facts),
        "exists": facts.exists(),
        "verdict": "healthy",
        "issues": [],
        "tables": {},
        "missing_tables": [],
    }
    if not facts.exists():
        result["verdict"] = "missing"
        result["issues"].append("facts.db missing - run 'vrp index' + 'vrp etl' (or 'vrp run') first")
        return result
    try:
        con = dbpath.ro_connect(facts)
    except sqlite3.DatabaseError as exc:
        result["verdict"] = "unreadable"
        result["issues"].append(f"cannot open as SQLite: {exc} - run 'vrp repair <repo> --rebuild'")
        return result
    try:
        try:
            con.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlite3.DatabaseError as exc:
            # 首查即炸（文件头损坏/非库文件）：一切表访问均不可用。
            result["verdict"] = "unreadable"
            result["issues"].append(f"not openable as a database: {exc} - run 'vrp repair <repo> --rebuild'")
            return result
        try:
            lines = [str(r[0]) for r in con.execute("PRAGMA integrity_check").fetchall()]
            if lines and lines[0] == "ok":
                result["integrity"] = "ok"
            else:
                first = lines[0][:80] if lines else "no result"
                result["integrity"] = "errors"
                result["verdict"] = "degraded"
                result["issues"].append(f"integrity_check reported errors ({first}) - run 'vrp repair <repo> --rebuild'")
        except sqlite3.DatabaseError as exc:
            result["integrity"] = "errors"
            result["verdict"] = "degraded"
            result["issues"].append(f"integrity_check failed: {exc} - run 'vrp repair <repo> --rebuild'")
        present: set[str] = set()
        try:
            present = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        except sqlite3.DatabaseError:
            pass  # 已由 integrity/integrity_check 面捕获
        missing = [t for t in EXPECTED_TABLES if t not in present]
        result["missing_tables"] = missing
        if missing:
            result["verdict"] = "degraded"
            result["issues"].append(
                f"schema drift: missing table(s) {', '.join(missing)} - run 'vrp repair <repo> --rebuild'"
            )
        for table in EXPECTED_TABLES:
            if table not in present:
                result["tables"][table] = {"status": "missing", "rows": None}
                continue
            try:
                count = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                result["tables"][table] = {"status": "ok", "rows": count}
            except sqlite3.DatabaseError:
                result["tables"][table] = {"status": "unreadable", "rows": None}
                result["verdict"] = "degraded"
                result["issues"].append(
                    f"table '{table}' unreadable (corruption localized) - run 'vrp repair <repo> --rebuild'"
                )
        if "meta" in present:
            try:
                row = con.execute("SELECT value FROM meta WHERE key='etl_at'").fetchone()
                if row is None:
                    result["verdict"] = "degraded"
                    result["issues"].append("meta lacks etl_at (never etl-ed) - run 'vrp etl <repo>' first")
            except sqlite3.DatabaseError:
                pass  # tables 扫描面已捕获
    finally:
        con.close()
    return result


def _salvage_owned(facts: Path) -> tuple[dict[str, tuple[list[str], list[tuple]]], list[str]]:
    """容损抢救 OWNED_TABLES + 非 etl findings：逐表 DatabaseError 计损。"""
    snap: dict[str, tuple[list[str], list[tuple]]] = {}
    lost: list[str] = []
    con = dbpath.ro_connect(facts)
    try:
        for table in etl.OWNED_TABLES:
            try:
                cur = con.execute(f"SELECT * FROM {table}")
                snap[table] = ([d[0] for d in cur.description], cur.fetchall())
            except sqlite3.DatabaseError:
                lost.append(table)
        try:
            cur = con.execute("SELECT * FROM findings WHERE source != 'etl'")
            snap["findings_kept"] = ([d[0] for d in cur.description], cur.fetchall())
        except sqlite3.DatabaseError:
            lost.append("findings (non-etl)")
    finally:
        con.close()
    return snap, lost


def rebuild(repo: Path, cbm_name: str | None = None) -> dict:
    """L13 重建执行臂：备份 -> 容损抢救 -> full 重建 -> 回植+二遍复验。"""
    repo = repo.resolve()
    facts = repo / ".vrp" / "facts.db"
    name = cbm_name or repo.name
    pre = diagnose(repo)
    snap: dict[str, tuple[list[str], list[tuple]]] = {}
    lost: list[str] = []
    backup: Path | None = None
    if facts.exists():
        snap, lost = _salvage_owned(facts)
        backup = facts.with_name(f"{facts.name}.repair-{_utc_stamp()}.bak")
        if backup.exists():
            backup.unlink()
        facts.rename(backup)
        for suffix in ("-wal", "-shm"):
            side = facts.with_name(facts.name + suffix)
            if side.exists():
                side.rename(backup.with_name(backup.name + suffix))
    stats = etl.run_etl(repo, name, full=True)
    restore_warnings: list[str] = []
    if snap:
        con = sqlite3.connect(facts)
        try:
            restore_warnings = etl.restore_owned(con, snap)
            con.commit()
        finally:
            con.close()
        # 第二遍全量：把抢救行纳入 snapshot/F2 复验的生产路径（stale 标记
        # + tmp 库原子换库），不在 repair 里另造 revalidate 逻辑。
        stats = etl.run_etl(repo, name, full=True)
    post = diagnose(repo)
    return {
        "action": "rebuild",
        "facts_db": str(facts),
        "backup": str(backup) if backup else None,
        "pre_verdict": pre["verdict"],
        "pre_issues": pre["issues"],
        "salvaged_rows": {table: len(rows) for table, (_, rows) in snap.items()},
        "unsalvageable": lost,
        "restore_warnings": restore_warnings,
        "rebuild_stats": {
            k: stats[k] for k in ("mode", "symbols", "edges", "incremental_fallback") if k in stats
        },
        "post_verdict": post["verdict"],
        "post_issues": post["issues"],
    }


def render_text(result: dict) -> str:
    """L13 英文人读面（ASCII；sbom/xrepo render_text 先例）。"""
    if result.get("action") == "rebuild":
        lines = ["vrp repair --rebuild - facts.db corruption repair (L13)"]
        lines.append(f"pre-verdict  : {result['pre_verdict']}")
        if result.get("backup"):
            lines.append(f"backup       : {result['backup']}")
        salvaged = result.get("salvaged_rows") or {}
        if salvaged:
            detail = ", ".join(f"{k}={v}" for k, v in sorted(salvaged.items()))
            lines.append(f"salvaged     : {detail}")
        else:
            lines.append("salvaged     : nothing (owned tables unreadable or db absent)")
        if result.get("unsalvageable"):
            lines.append("unsalvageable: " + ", ".join(result["unsalvageable"]))
        stats = result.get("rebuild_stats") or {}
        lines.append(f"rebuilt      : symbols={stats.get('symbols')} edges={stats.get('edges')}")
        for warn in result.get("restore_warnings") or []:
            lines.append(f"warning      : {warn}")
        lines.append(f"post-verdict : {result['post_verdict']}")
        for issue in result.get("post_issues") or []:
            lines.append(f"post-issue   : {issue}")
        return "\n".join(lines)
    lines = ["vrp repair - facts.db diagnosis (L13)"]
    lines.append(f"facts.db : {result['facts_db']}")
    lines.append(f"verdict  : {result['verdict']}")
    for issue in result.get("issues") or []:
        lines.append(f"issue    : {issue}")
    tables = result.get("tables") or {}
    if tables:
        problems = [f"{k}:{v['status']}" for k, v in tables.items() if v["status"] != "ok"]
        ok_count = sum(1 for v in tables.values() if v["status"] == "ok")
        tail = f", problems: {', '.join(problems)}" if problems else ""
        lines.append(f"tables   : {ok_count} ok{tail}")
    if result["verdict"] == "healthy":
        lines.append("no repair needed - facts.db is healthy")
    elif result["verdict"] != "missing":
        lines.append(
            "next step: vrp repair <repo> --rebuild (keeps a .repair-<ts>.bak of the current file;"
            " rebuilds derived tables from the CBM index, salvages readable owned tables)"
        )
    return "\n".join(lines)

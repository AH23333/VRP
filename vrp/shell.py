"""Y24 `vrp shell`：facts.db 人肉探索 REPL（交互式只读查询面）。

判定"绕"（构想v12 Y24）：code.interact stdlib 起步 + 预置查询模板；
sqlite3 REPL 是交互形态权威，datasette 只学其查询模板/分页形态、
CLI 化零服务端（三红线不动）。复杂度控制：MCP 工具族（S12）已覆盖
程序化查询，本命令只补"人肉探索"面。

纪律：
- 连接只读（dbpath.ro_connect mode=ro——探索不落任何写）；
- 非 TTY 诚实退出 rc=1（chat 先例：管道模式不静默降级为一次性执行；
  脚本化查询走 'vrp mcp' 或 CLI 查询命令）；
- 预置模板全部参数绑定 SQL（动态表名仅 sqlite_master 来源 + PRAGMA
  面，f-string 内插标识符 {table} 在 SQL census 白名单内）；
- banner ASCII 英文（打印面纪律；code.interact 是 stdlib 打印出口，
  不经 cli.py print 面）。
"""

from __future__ import annotations

import code
import sqlite3
import sys
from pathlib import Path

from . import dbpath

_BANNER_HELP = """helpers (try these):
  tables()          - all tables with row counts
  schema(table)     - columns of one table
  q(sql, *params)   - any parameterized read-only query
  sym(name)         - symbol lookup (name or qualified name)
  callers(name)     - incoming edges: who calls it
  callees(name)     - outgoing edges: what it calls
  slices()          - slice list (active first)
  structure()       - structure module payloads
  con / repo        - raw read-only connection / repo path
example: q('SELECT count(*) FROM edges')
exit    : exit() or Ctrl-Z then Enter"""


def build_namespace(con: sqlite3.Connection, repo: Path) -> dict:
    """预置查询模板命名空间（独立函数面：REPL 之外可单测直调）。

    模板面（datasette 学来的"常用查询先行"）：表概览/单表结构/符号
    查找/调用双向/切片/结构——人肉探索的高频路径一个函数名到达；
    ``q`` 兜底任意参数化只读查询。
    """

    def q(sql: str, *params):
        return con.execute(sql, params).fetchall()

    def tables():
        names = [
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
        out = []
        for table in names:
            out.append((table, con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]))
        return out

    def schema(table: str):
        return con.execute(f"PRAGMA table_info({table})").fetchall()

    def sym(name: str):
        return con.execute(
            "SELECT fid, qualified_name, label, file_path, start_line, end_line"
            " FROM symbols WHERE name = ? OR qualified_name LIKE ?"
            " ORDER BY qualified_name LIMIT 50",
            (name, "%" + name),
        ).fetchall()

    def callers(name: str):
        return con.execute(
            "SELECT s.qualified_name, e.type, e.line FROM edges e"
            " JOIN symbols s ON s.fid = e.src_fid"
            " WHERE e.dst_fid IN (SELECT fid FROM symbols WHERE name = ? OR qualified_name LIKE ?)"
            " ORDER BY s.qualified_name, e.type LIMIT 100",
            (name, "%" + name),
        ).fetchall()

    def callees(name: str):
        return con.execute(
            "SELECT s.qualified_name, e.type, e.line FROM edges e"
            " JOIN symbols s ON s.fid = e.dst_fid"
            " WHERE e.src_fid IN (SELECT fid FROM symbols WHERE name = ? OR qualified_name LIKE ?)"
            " ORDER BY s.qualified_name, e.type LIMIT 100",
            (name, "%" + name),
        ).fetchall()

    def slices():
        return con.execute(
            "SELECT slice_id, name, status, summary FROM slices"
            " ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END, slice_id"
        ).fetchall()

    def structure():
        return con.execute(
            "SELECT id, status, payload_json FROM structure ORDER BY id"
        ).fetchall()

    return {
        "con": con,
        "repo": repo,
        "q": q,
        "tables": tables,
        "schema": schema,
        "sym": sym,
        "callers": callers,
        "callees": callees,
        "slices": slices,
        "structure": structure,
    }


def _banner(repo: Path, facts: Path) -> str:
    head = (
        "vrp shell - interactive read-only exploration of facts.db\n"
        f"repo: {repo}\n"
        f"facts: {facts}\n"
    )
    return head + _BANNER_HELP


def run_shell(repo: Path, isatty: bool | None = None) -> dict:
    """`vrp shell` 入口：TTY 门 → 只读连接 → code.interact REPL。

    返回 {"facts_db"}（连接已关）；非 TTY SystemExit rc=1（chat 同款
    诚实面——交互命令在管道里不静默降级）。
    """
    repo = Path(repo)
    if isatty is None:
        isatty = sys.stdin.isatty()
    if not isatty:
        raise SystemExit(
            "vrp shell requires an interactive terminal (TTY) - pipe mode is not supported;"
            " for scripted queries use 'vrp mcp' or the CLI query commands"
        )
    facts = repo / ".vrp" / "facts.db"
    if not facts.exists():
        raise SystemExit(f"facts.db missing - run 'vrp run' first: {facts}")
    con = dbpath.ro_connect(facts)
    try:
        code.interact(banner=_banner(repo, facts), local=build_namespace(con, repo), exitmsg="")
    finally:
        con.close()
    return {"facts_db": str(facts)}

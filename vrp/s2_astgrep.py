from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path

from . import procs

FINDINGS_SOURCE = "s2-astgrep"
RULES_DIR = Path(__file__).parent / "rules" / "s2"

RULE_META: dict[str, tuple[str, str]] = {
    "js-console-log": ("P1", "debug-print"),
    "ts-console-log": ("P1", "debug-print"),
    "ts-empty-catch": ("P3", "swallowed-error"),
    "ts-todo-comment": ("P3", "debris-marker"),
    "ts-prototype-name": ("P3", "prototype-name"),
    "py-print-debug": ("P1", "debug-print"),
    "py-bare-except": ("P3", "swallowed-error"),
    "py-todo-comment": ("P3", "debris-marker"),
    "py-prototype-name": ("P3", "prototype-name"),
    "py-eval-exec": ("P5", "dynamic-exec"),
    "py-unsafe-deserialize": ("P5", "unsafe-deserialize"),
    "py-sql-concat": ("P5", "sql-concat"),
    # EE1 (#246, 构想v14)：ts/js 安全面——kind 统一 security-candidate
    # （与 s2_secscan 内置登记表同一查询面；pathology P5）
    "ts-eval-call": ("P5", "security-candidate"),
    "js-eval-call": ("P5", "security-candidate"),
    "ts-inner-html": ("P5", "security-candidate"),
}


def find_astgrep() -> str | None:
    env = os.environ.get("VRP_ASTGREP_BIN")
    if env and Path(env).is_file():
        return env
    sandbox = Path(__file__).parent.parent / "work" / "astgrep" / "node_modules" / "@ast-grep"
    if sandbox.is_dir():
        for pkg in sorted(sandbox.iterdir()):
            for name in ("ast-grep.exe", "ast-grep", "sg.exe", "sg"):
                cand = pkg / name
                if cand.is_file():
                    return str(cand)
    for name in ("ast-grep", "ast-grep.exe", "sg", "sg.exe"):
        found = shutil.which(name)
        if found:
            return found
    return None


def rule_id_of(rule_file: Path) -> str | None:
    for line in rule_file.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("id:"):
            return stripped[3:].strip()
    return None


def run_rule(bin_path: str, rule_file: Path, scan_root: Path) -> list[dict]:
    # R-AM: 树杀超时（procs.run_tree，#84 孙进程孤儿纪律——VRP_ASTGREP_BIN/which 可命中
    # npm .cmd 垫片，超时只杀 cmd.exe 直子后 node 孙进程持管道孤儿）；超时跟本模块
    # 失败契约走 RuntimeError（rc!=0 同款），TimeoutExpired 不逃逸
    rr = procs.run_tree(
        [bin_path, "scan", "--rule", str(rule_file), "--json", str(scan_root)],
        timeout=300,
    )
    if rr["timed_out"]:
        raise RuntimeError(f"ast-grep scan timed out after 300s: {rr['stderr'][:500]}")
    if rr["returncode"] != 0:
        raise RuntimeError(f"ast-grep scan failed (rc={rr['returncode']}): {rr['stderr'][:500]}")
    try:
        matches = json.loads(rr["stdout"])
    except json.JSONDecodeError as exc:
        # rc == 0 with non-JSON stdout (warnings mixed in, truncated output) -
        # same failure surface as rc != 0, same RuntimeError contract
        raise RuntimeError(f"ast-grep scan produced non-JSON output (rc=0): {exc}") from exc
    if not isinstance(matches, list):
        # AU-5（R-AU）：合法 JSON 非 list（上游形状漂移，VRP_ASTGREP_BIN/
        # which 可命中未钉 PATH 版本）——与 non-JSON 同失败契约 RuntimeError，
        # 不裸抛 TypeError 击穿 guard 元组（MCP _guard 无 TypeError）
        raise RuntimeError(f"ast-grep scan produced non-list JSON output (rc=0): {rr['stdout'][:200]!r}")
    return matches


def _anchor_symbol(con: sqlite3.Connection, rel_path: str, line: int) -> str | None:
    row = con.execute(
        "SELECT fid FROM symbols WHERE file_path = ? AND start_line IS NOT NULL"
        " AND start_line <= ? AND (end_line IS NULL OR end_line >= ?)"
        " ORDER BY start_line DESC LIMIT 1",
        (rel_path, line, line),
    ).fetchone()
    return row[0] if row else None


def scan(
    facts_db: sqlite3.Connection,
    repo: Path,
    bin_path: str | None = None,
    exclude=None,
) -> dict:
    bin_path = bin_path or find_astgrep()
    if bin_path is None:
        raise RuntimeError("ast-grep binary not found (set VRP_ASTGREP_BIN or install work/astgrep sandbox)")

    per_rule: dict[str, int] = {}
    anchored = 0
    rejected = 0
    excluded = 0
    rows: list[tuple] = []

    for rule_file in sorted(RULES_DIR.glob("*.yml")):
        rid = rule_id_of(rule_file)
        if rid is None or rid not in RULE_META:
            raise RuntimeError(f"rule file {rule_file.name} has no id or no RULE_META entry")
        pathology, kind = RULE_META[rid]
        matches = run_rule(bin_path, rule_file, repo)
        count = 0
        for m in matches:
            abs_file = Path(m["file"])
            try:
                rel = abs_file.relative_to(repo).as_posix()
            except ValueError:
                rejected += 1
                continue
            if exclude is not None and exclude.match(rel):
                # --exclude 后置过滤（引擎仍扫全仓；排除=用户声明的非信号面）
                excluded += 1
                continue
            line = m["range"]["start"]["line"] + 1
            end_line = m["range"]["end"]["line"] + 1
            if not (repo / rel).is_file():
                rejected += 1
                continue
            src_line_count = len((repo / rel).read_text(encoding="utf-8", errors="replace").splitlines())
            if line > src_line_count:
                rejected += 1
                continue
            anchor = _anchor_symbol(facts_db, rel, line)
            if anchor is not None:
                anchored += 1
            payload = json.dumps(
                {
                    "rule": rid,
                    "snippet": m.get("text", ""),
                    "language": m.get("language", ""),
                    "severity": m.get("severity", ""),
                    "note": m.get("note", ""),
                },
                ensure_ascii=False,
            )
            rows.append((pathology, kind, FINDINGS_SOURCE, anchor, None, rel, line, end_line, payload))
            count += 1
        per_rule[rid] = count

    facts_db.execute("DELETE FROM findings WHERE source = ?", (FINDINGS_SOURCE,))
    facts_db.executemany(
        "INSERT INTO findings (pathology, kind, source, anchor_fid, related_fid, file_path, start_line, end_line, payload_json)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        rows,
    )
    facts_db.commit()
    result = {"total": len(rows), "anchored": anchored, "rejected": rejected, "per_rule": per_rule}
    if exclude is not None:
        result["excluded"] = excluded
    return result

"""EE3（#253）：bandit 外部引擎可选面——Python SAST 子进程外呼。

契约同 s2 既有引擎：scan(facts_db, repo) → DELETE+INSERT findings（source
's2-bandit'）→ commit → dict。缺失优雅降级（p4/jscpd 先例，构想v14 EE3）：
find_bandit() 为 None 时返回 {"skipped": reason}，零行写入不抛错——EE1
内置面独立成立，不依赖本引擎。

子进程外呼（#248 预付结论）：零链接（不 import bandit）、零修改、不分发
（用户侧 pip 安装或 VRP_BANDIT_BIN 自备）；bandit rc 语义实证（1.9.4 探针）：
0=干净或文件级 errors[]（JSON 内诚实上报），1=有发现，其余=真失败 RuntimeError。

与 s2-secscan/s2-astgrep 的诚实重叠记档（EE1 同款裁决）：B602/B324 等
与内置登记表/ast-grep 危险 API 族命中同位置——append-only 两源并存，
行级去重交消费端；bandit 独有价值=B1xx 断言面/B3xx 弱 hash 面/B4xx 黑名单
导入面等内置登记表不覆盖的规则族。
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path

from . import git_scope, procs, testsig
from .s0_precheck import IGNORE_DIRS

FINDINGS_SOURCE = "s2-bandit"

RUN_TIMEOUT = 300
# 显式文件列表分块：Windows CreateProcess 命令行 ~32k 字符墙——200 文件/块
# （平均绝对路径 ~120 字符）留 8k 余量；块序=os.walk 确定序。
CHUNK = 200

SKIPPED_REASON = "bandit not found (pip install bandit or set VRP_BANDIT_BIN)"


def find_bandit() -> str | None:
    """env 覆盖 → PATH（vulture 先例；pip 装机即 PATH 命中）。"""
    env = os.environ.get("VRP_BANDIT_BIN")
    if env and Path(env).is_file():
        return env
    return shutil.which("bandit")


def _iter_py_files(repo: Path):
    """repo 下 py 文件确定序遍历（目录剪枝同 precheck IGNORE_DIRS）。"""
    for root, dirs, files in os.walk(repo):
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS)
        for name in sorted(files):
            if name.endswith(".py"):
                yield Path(root) / name


def _targets(repo: Path, exclude=None) -> tuple[list[list[Path]], int, int, int]:
    """分块扫描目标（test/synthetic 排除同 secscan——B101 断言面不进测试树噪音）。

    返回 (chunks, skipped_test, skipped_exclude, skipped_ignored)——exclude
    计数独立于 test 计数（--exclude 是用户声明面，审计可见）；ignored =
    git 裁定的 .gitignore 越界面（git_scope，非 git 仓恒 0 保持全量）。
    """
    allowed = git_scope.not_ignored_files(repo)
    files: list[Path] = []
    skipped_test = 0
    skipped_exclude = 0
    skipped_ignored = 0
    for path in _iter_py_files(repo):
        rel = path.relative_to(repo).as_posix()
        if exclude is not None and exclude.match(rel):
            skipped_exclude += 1
            continue
        if allowed is not None and rel not in allowed:
            # git 裁定越界（gitignored）：不进 bandit 目标面——自仓 dogfood
            # 实录 verify/ 语料+work/archive 曾贡献 887 findings
            skipped_ignored += 1
            continue
        if testsig.is_test_path(rel) or testsig.is_synthetic_path(rel):
            skipped_test += 1
            continue
        files.append(path)
    chunks = [files[i : i + CHUNK] for i in range(0, len(files), CHUNK)]
    return chunks, skipped_test, skipped_exclude, skipped_ignored


def _run_bandit(bin_path: str, targets: list[Path]) -> dict:
    # R-AM：树杀超时（procs.run_tree，#84 孙进程孤儿纪律）。
    rr = procs.run_tree(
        [bin_path, "-f", "json", "-q", *[str(p) for p in targets]],
        timeout=RUN_TIMEOUT,
    )
    if rr["timed_out"]:
        raise RuntimeError(f"bandit timed out after {RUN_TIMEOUT}s: {rr['stderr'][:500]}")
    if rr["returncode"] not in (0, 1):
        # rc 1=有发现是正常面（探针实证）；0=干净或文件级 errors[]；其余=真失败
        raise RuntimeError(
            f"bandit failed (rc={rr['returncode']}): {rr['stderr'][:500]}"
        )
    try:
        data = json.loads(rr["stdout"])
    except json.JSONDecodeError as exc:
        # rc==0 但 stdout 非 JSON（上游形状漂移/VRP_BANDIT_BIN 命中异版）——
        # 与 non-list 同失败契约 RuntimeError，不裸抛击穿 guard 元组
        raise RuntimeError(f"bandit produced non-JSON output (rc=0): {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(
            f"bandit produced non-dict JSON output: {rr['stdout'][:200]!r}"
        )
    return data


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
    """bandit 扫描→findings 归一化（kind security-candidate，P5，source 标引擎名）。"""
    bin_path = bin_path or find_bandit()
    if bin_path is None:
        return {"skipped": SKIPPED_REASON}

    chunks, skipped_test, skipped_exclude, skipped_ignored = _targets(repo, exclude)
    hits: list[tuple[str, int, int, dict]] = []
    errors = 0
    files_scanned = 0
    for chunk in chunks:
        data = _run_bandit(bin_path, chunk)
        results = data.get("results")
        if not isinstance(results, list):
            raise RuntimeError("bandit produced non-list results (upstream shape drift)")
        chunk_errors = data.get("errors")
        if isinstance(chunk_errors, list):
            errors += len(chunk_errors)
        files_scanned += len(chunk)
        for r in results:
            if not isinstance(r, dict):
                raise RuntimeError("bandit produced non-dict result entry")
            try:
                rel = Path(str(r.get("filename", ""))).relative_to(repo).as_posix()
            except ValueError:
                continue  # repo 外文件（VRP_BANDIT_BIN 异版防御）诚实丢弃
            line = int(r.get("line_number") or 0)
            hits.append((rel, line, r))
    hits.sort(key=lambda h: (h[0], h[1], str(h[2].get("test_id", ""))))

    rows: list[tuple] = []
    per_rule: dict[str, int] = {}
    anchored = 0
    for rel, line, r in hits:
        rule = str(r.get("test_id", ""))
        anchor = _anchor_symbol(facts_db, rel, line)
        if anchor is not None:
            anchored += 1
        payload = json.dumps(
            {
                "rule_id": rule,
                "severity": str(r.get("issue_severity", "")).lower(),
                "language": "py",
                "evidence": str(r.get("issue_text", "")),
                "confidence": str(r.get("issue_confidence", "")).lower(),
                "test_name": str(r.get("test_name", "")),
            },
            ensure_ascii=False,
        )
        rows.append(
            (
                "P5",
                "security-candidate",
                FINDINGS_SOURCE,
                anchor,
                None,
                rel,
                line,
                line,
                payload,
            )
        )
        per_rule[rule] = per_rule.get(rule, 0) + 1

    facts_db.execute("DELETE FROM findings WHERE source = ?", (FINDINGS_SOURCE,))
    facts_db.executemany(
        "INSERT INTO findings (pathology, kind, source, anchor_fid, related_fid, file_path, start_line, end_line, payload_json)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        rows,
    )
    facts_db.commit()
    result = {
        "total": len(rows),
        "anchored": anchored,
        "per_rule": per_rule,
        "files_scanned": files_scanned,
        "skipped_test": skipped_test,
        "skipped_ignored": skipped_ignored,
        "errors": errors,
    }
    if exclude is not None:
        result["skipped_exclude"] = skipped_exclude
    return result

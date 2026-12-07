"""EE1+EE2（构想v14，#246）：内置 sink 登记表——零第三方依赖的 Python AST
安全候选检测器，外加入口可达性标注（EE2）。

设计裁决（构想v14-安全面扩展规划）：
- 纯 stdlib（ast/json/sqlite3）：ast-grep 缺席时安全面仍可用；关键字实参
  语义（shell=True/verify=False/Loader=...）AST 精确判定，YAML 模式难表达。
- 命中入 findings：pathology=P5、kind=security-candidate（统一安全查询面，
  EE5 审查场景按 kind 单口取全）、source=s2-secscan。
- 与 ast-grep 既有危险 API 族（py-eval-exec/py-unsafe-deserialize/
  py-sql-concat）诚实重叠：本模块是零依赖语义面，ast-grep 是工具面——
  append-only 纪律下两源并存，行级去重交给消费端（同锚不同 source 可见）。
- EE2：payload 带 reachable_from_entry/entry_chain——从 Module/File 符号
  （模块级代码=导入即执行入口）沿 CALLS 边 BFS，最短链=qualified_name 序；
  测试目录/合成路径不入口。anchor 为 None 时两键为 false/None（未知面）。

census 纪律：本模块零外部进程、零异步原语、json 只做 dumps。
"""

from __future__ import annotations

import ast
import json
import os
import sqlite3
import warnings
from collections import deque
from pathlib import Path

from . import git_scope, testsig
from .s0_precheck import IGNORE_DIRS
from .s2_astgrep import _anchor_symbol

FINDINGS_SOURCE = "s2-secscan"

# ---------- EE1：内置 sink 登记表（bandit 分类法蓝本，stdlib 语义面） ----------

SEVERITY: dict[str, str] = {
    "py-sec-eval-exec": "high",
    "py-sec-unsafe-deserialize": "high",
    "py-sec-shell-true": "high",
    "py-sec-request-no-verify": "high",
    "py-sec-mktemp": "high",
    "py-sec-sql-concat": "high",
    "py-sec-sql-interp": "low",
    "py-sec-os-system": "medium",
    "py-sec-weak-hash": "low",
}

SINK_REGISTRY: tuple[dict[str, str], ...] = (
    {"rule_id": "py-sec-eval-exec", "severity": "high",
     "summary": "eval/exec dynamic execution (B307/B102)"},
    {"rule_id": "py-sec-unsafe-deserialize", "severity": "high",
     "summary": "pickle/dill load(s); yaml.load(_all) without safe Loader;"
                " yaml.unsafe_load/full_load(_all) (B301/B506)"},
    {"rule_id": "py-sec-shell-true", "severity": "high",
     "summary": "subprocess call with shell=True (B602)"},
    {"rule_id": "py-sec-request-no-verify", "severity": "high",
     "summary": "requests/httpx call with verify=False (B501)"},
    {"rule_id": "py-sec-mktemp", "severity": "high",
     "summary": "tempfile.mktemp race-prone temp file (B306)"},
    {"rule_id": "py-sec-sql-concat", "severity": "high",
     "summary": "SQL execute with +/-concat, %-format or .format() (B608)"},
    {"rule_id": "py-sec-sql-interp", "severity": "low",
     "summary": "SQL execute with f-string interpolation (B608; often placeholder/"
                "identifier building - #247 dogfood: 222/231 hits were this form, tiered low)"},
    {"rule_id": "py-sec-os-system", "severity": "medium",
     "summary": "os.system/os.popen shell escape (B605/B607)"},
    {"rule_id": "py-sec-weak-hash", "severity": "low",
     "summary": "md5/sha1 weak hash, usedforsecurity=False exempt (B324;"
                " often non-security use, hence low)"},
)

_PICKLE_MODULES = frozenset({"pickle", "cPickle", "_pickle", "dill"})
_SAFE_YAML_LOADERS = frozenset({"SafeLoader", "CSafeLoader", "BaseLoader", "CBaseLoader"})
_SUBPROCESS_FUNCS = frozenset({"run", "call", "check_call", "check_output", "Popen"})
_HTTP_FUNCS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "request"})
_SQL_EXEC = frozenset({"execute", "executemany"})
_WEAK_HASHES = frozenset({"md5", "sha1"})


def _kw_is(node: ast.Call, name: str, value: object) -> bool:
    """关键字实参 kwarg == value（恒等比较，1 is True 为 False 不误报）。"""
    for kw in node.keywords:
        if kw.arg == name and isinstance(kw.value, ast.Constant) and kw.value.value is value:
            return True
    return False


def _yaml_loader_safe(node: ast.Call) -> bool:
    """yaml.load 的 Loader 实参（关键字或第 2 位置实参）指向安全 Loader。

    实参形态两见：裸名 SafeLoader / 限定名 yaml.SafeLoader（Attribute 取 attr）。
    """
    loader: ast.expr | None = None
    for kw in node.keywords:
        if kw.arg == "Loader":
            loader = kw.value
    if loader is None and len(node.args) >= 2:
        loader = node.args[1]
    if isinstance(loader, ast.Name):
        return loader.id in _SAFE_YAML_LOADERS
    return isinstance(loader, ast.Attribute) and loader.attr in _SAFE_YAML_LOADERS


def _sql_arg_concat(arg: ast.expr) -> bool:
    """execute 首实参为经典拼接/格式化形态：+/% 二元（至少一侧非常量——
    双常量拼接编译期可证安全不报）、str.format 调用（B608 经典形=high 层）。"""
    if isinstance(arg, ast.BinOp) and isinstance(arg.op, (ast.Add, ast.Mod)):
        return not (isinstance(arg.left, ast.Constant) and isinstance(arg.right, ast.Constant))
    return isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) and arg.func.attr == "format"


def _sql_arg_interp(arg: ast.expr) -> bool:
    """execute 首实参为 f-string 插值形态（含字面量隐式拼接带插值段）。

    #247 dogfood 实证：该形态 222/231 命中为本仓占位符串（IN ({marks})）/
    表名插值构建，经典注入形被淹没——独立低层规则 py-sec-sql-interp，
    真插值注入（f"...{user_input}"）仍被捕获（severity low 不丢候选）。
    """
    return isinstance(arg, ast.JoinedStr) and any(isinstance(v, ast.FormattedValue) for v in arg.values)


def _hashlib_new_weak(node: ast.Call) -> bool:
    """hashlib.new("md5"/"sha1")（大小写不敏感）。"""
    if not node.args:
        return False
    first = node.args[0]
    return isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value.lower() in _WEAK_HASHES


def _classify_call(node: ast.Call) -> list[str]:
    """单次调用命中的规则 id 列表（去重排序——同一调用可叠多条规则）。"""
    hits: set[str] = set()
    func = node.func
    if isinstance(func, ast.Name):
        if func.id in ("eval", "exec"):
            hits.add("py-sec-eval-exec")
        return sorted(hits)
    if not isinstance(func, ast.Attribute):
        return sorted(hits)
    attr = func.attr
    module = func.value.id if isinstance(func.value, ast.Name) else ""
    if module == "builtins" and attr in ("eval", "exec"):
        hits.add("py-sec-eval-exec")
    if module in _PICKLE_MODULES and attr in ("load", "loads"):
        hits.add("py-sec-unsafe-deserialize")
    if module == "yaml" and (
        attr in ("unsafe_load", "full_load", "unsafe_load_all", "full_load_all")
        or (attr in ("load", "load_all") and not _yaml_loader_safe(node))
    ):
        hits.add("py-sec-unsafe-deserialize")
    if module == "subprocess" and attr in _SUBPROCESS_FUNCS and _kw_is(node, "shell", True):
        hits.add("py-sec-shell-true")
    if module in ("requests", "httpx") and attr in _HTTP_FUNCS and _kw_is(node, "verify", False):
        hits.add("py-sec-request-no-verify")
    if module == "tempfile" and attr == "mktemp":
        hits.add("py-sec-mktemp")
    if module == "os" and attr in ("system", "popen"):
        hits.add("py-sec-os-system")
    if module == "hashlib" and not _kw_is(node, "usedforsecurity", False) and (
        attr in _WEAK_HASHES or (attr == "new" and _hashlib_new_weak(node))
    ):
        hits.add("py-sec-weak-hash")
    if attr in _SQL_EXEC and node.args:
        if _sql_arg_concat(node.args[0]):
            hits.add("py-sec-sql-concat")
        elif _sql_arg_interp(node.args[0]):
            hits.add("py-sec-sql-interp")
    return sorted(hits)


def _evidence(source: str, node: ast.Call) -> str:
    """调用源码段（单行化+截断），payload 证据行。"""
    segment = ast.get_source_segment(source, node) or ""
    flat = " ".join(segment.split())
    if len(flat) > 160:
        flat = flat[:160] + "..."
    return flat


def _iter_py_files(repo: Path):
    """repo 下 py 文件确定序遍历（目录段剪枝同 precheck IGNORE_DIRS）。"""
    for root, dirs, files in os.walk(repo):
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS)
        for name in sorted(files):
            if name.endswith(".py"):
                yield Path(root) / name


# ---------- EE2：入口可达性（模块级代码=入口，CALLS 边 BFS 最短链） ----------


def _entry_reach(con: sqlite3.Connection) -> tuple[dict[str, int], dict[str, str | None]]:
    """(dist, parent)：Module/File 符号（非测试/非合成）为根沿 CALLS 边 BFS。

    Module/File=模块级代码（导入即执行）即入口；parent 用于回溯最短链。
    邻接序 SQL ORDER BY 钉死，BFS 首现父节点确定。
    """
    roots: list[str] = []
    for fid, file_path in con.execute(
        "SELECT fid, file_path FROM symbols WHERE label IN ('Module', 'File') ORDER BY fid"
    ):
        if file_path and not testsig.is_test_path(file_path) and not testsig.is_synthetic_path(file_path):
            roots.append(fid)
    adj: dict[str, list[str]] = {}
    for src_fid, dst_fid in con.execute(
        "SELECT src_fid, dst_fid FROM edges WHERE type = 'CALLS' ORDER BY src_fid, dst_fid"
    ):
        adj.setdefault(src_fid, []).append(dst_fid)
    dist: dict[str, int] = {}
    parent: dict[str, str | None] = {}
    queue: deque[str] = deque()
    for fid in roots:
        if fid not in dist:
            dist[fid] = 0
            parent[fid] = None
            queue.append(fid)
    while queue:
        cur = queue.popleft()
        for nxt in adj.get(cur, ()):
            if nxt not in dist:
                dist[nxt] = dist[cur] + 1
                parent[nxt] = cur
                queue.append(nxt)
    return dist, parent


def _qualified_names(con: sqlite3.Connection) -> dict[str, str]:
    return {fid: qn for fid, qn in con.execute("SELECT fid, qualified_name FROM symbols")}


def _entry_chain(anchor: str | None, dist: dict[str, int], parent: dict[str, str | None],
                 names: dict[str, str]) -> list[str] | None:
    """anchor 的入口最短链（qualified_name 序，入口在前）；不可达/无锚=None。"""
    if anchor is None or anchor not in dist:
        return None
    chain: list[str] = []
    cur: str | None = anchor
    while cur is not None:
        chain.append(names.get(cur, cur))
        cur = parent.get(cur)
    chain.reverse()
    return chain


# ---------- scan：s2 引擎契约（DELETE+INSERT findings→commit→dict） ----------


def scan(facts_db: sqlite3.Connection, repo: Path, exclude=None) -> dict:
    dist, parent = _entry_reach(facts_db)
    names = _qualified_names(facts_db)

    allowed = git_scope.not_ignored_files(repo)
    hits: list[tuple[str, int, int, str, str]] = []  # (rel, start, end, rule_id, evidence)
    files_scanned = 0
    skipped_test = 0
    skipped_syntax = 0
    skipped_exclude = 0
    skipped_ignored = 0
    for path in _iter_py_files(repo):
        rel = path.relative_to(repo).as_posix()
        if exclude is not None and exclude.match(rel):
            # --exclude 先于 test/synthetic 判定（用户声明面优先裁剪）
            skipped_exclude += 1
            continue
        if allowed is not None and rel not in allowed:
            # git 裁定越界（gitignored）：不进 secscan 面一一自仓 dogfood
            # 实录 verify/ 语料+work/archive 曾贡献 166 findings
            skipped_ignored += 1
            continue
        if testsig.is_test_path(rel) or testsig.is_synthetic_path(rel):
            skipped_test += 1
            continue
        source = path.read_text(encoding="utf-8", errors="replace")
        try:
            with warnings.catch_warnings():
                # 被扫文件 invalid escape 序列只产 SyntaxWarning 不影响解析——
                # 抑制（complexity.scan_py_file 同族：自仓冒烟实录 work/archive
                # 存档 scratch 的 '\*' 警告曾泄进 CLI stderr 污染人读面）
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(source)
        except SyntaxError:
            skipped_syntax += 1
            continue
        files_scanned += 1
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for rid in _classify_call(node):
                hits.append(
                    (rel, node.lineno, node.end_lineno or node.lineno, rid, _evidence(source, node))
                )
    hits.sort(key=lambda h: (h[0], h[1], h[2], h[3]))

    rows: list[tuple] = []
    per_rule: dict[str, int] = {}
    anchored = 0
    reachable = 0
    for rel, start, end, rid, evidence in hits:
        anchor = _anchor_symbol(facts_db, rel, start)
        if anchor is not None:
            anchored += 1
        chain = _entry_chain(anchor, dist, parent, names)
        if chain is not None:
            reachable += 1
        payload = json.dumps(
            {
                "rule_id": rid,
                "severity": SEVERITY[rid],
                "language": "py",
                "evidence": evidence,
                "reachable_from_entry": chain is not None,
                "entry_chain": chain,
            },
            ensure_ascii=False,
        )
        rows.append(("P5", "security-candidate", FINDINGS_SOURCE, anchor, None, rel, start, end, payload))
        per_rule[rid] = per_rule.get(rid, 0) + 1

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
        "reachable": reachable,
        "per_rule": per_rule,
        "files_scanned": files_scanned,
        "skipped_test": skipped_test,
        "skipped_ignored": skipped_ignored,
        "skipped_syntax": skipped_syntax,
    }
    if exclude is not None:
        result["skipped_exclude"] = skipped_exclude
    return result

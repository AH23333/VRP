"""S1: CBM runner - locate binary, index repo, guard schema, open CBM SQLite."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path

from . import dbpath, procs

DEFAULT_INSTALL = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "codebase-memory-mcp" / "codebase-memory-mcp.exe"


def find_cbm() -> Path:
    for name in ("codebase-memory-mcp", "cbm"):
        found = shutil.which(name)
        if found:
            return Path(found)
    if DEFAULT_INSTALL.exists():
        return DEFAULT_INSTALL
    raise FileNotFoundError(
        "codebase-memory-mcp binary not found (PATH or %LOCALAPPDATA%\\Programs\\codebase-memory-mcp)"
    )


def cache_dir(repo: Path | str | None = None) -> Path:
    """CBM 缓存目录解析（三层，用户零配置）。

    1. 环境变量 ``CBM_CACHE_DIR``——显式覆盖（deep 测试共享缓存等场景）
    2. ``<repo>/.vrp/cache/``——默认：缓存跟随被分析仓的 vrp 项目目录，
       与 facts.db 同居（.vrp 应被 gitignore），零手动设置
    3. ``~/.cache/codebase-memory-mcp``——无 repo 上下文的兜底（CBM 自身默认）
    """
    env = os.environ.get("CBM_CACHE_DIR")
    if env:
        return Path(env)
    if repo is not None:
        return Path(repo) / ".vrp" / "cache"
    return Path.home() / ".cache" / "codebase-memory-mcp"


def cbm_db_path(name: str, repo: Path | str | None = None) -> Path:
    return cache_dir(repo) / f"{name}.db"


def find_cbm_db(name: str, repo_path: str) -> Path | None:
    """Locate the CBM db for a repo.

    CBM may derive the project name from the full repo path (observed
    2026-11-04: a workspace context ignores ``--name``), so the db CBM
    actually writes can differ between runs: one run writes the legacy
    ``{name}.db``, the next the path-derived form. When several dbs carry
    this repo's provenance stamp (H3, written by ``index_repository``),
    the freshest mtime wins - the db the last ``vrp index`` wrote is the
    most recently modified one (dogfood 2026-11-29: the old blind legacy
    preference made etl consume pre-index content from a stale db while
    ``vrp index`` had just written a fresh derived db). Back-compat: with
    no stamped candidate, the legacy ``{name}.db`` keeps the old blind
    return (a foreign CBM db carries no vrp stamp - H3 treats it as
    unknown, never silently trusted over vrp's own index).
    """
    cdir = cache_dir(repo_path)
    stamped: list[tuple[float, Path]] = []
    if cdir.is_dir():
        for cand in sorted(cdir.glob("*.db")):
            try:
                if _recorded_repo_path(cand) == repo_path:
                    stamped.append((cand.stat().st_mtime, cand))
            except (RuntimeError, sqlite3.Error, OSError):
                continue
    if stamped:
        return max(stamped, key=lambda pair: pair[0])[1]
    db = cbm_db_path(name, repo_path)
    if db.exists():
        return db
    return None


REPO_PATH_META_KEY = "vrp_repo_path"


def _recorded_repo_path(db_path: Path) -> str | None:
    """Repo path recorded by a previous vrp indexing run, or None if unknown."""
    try:
        meta = read_store_meta(db_path)
    except (RuntimeError, sqlite3.Error):
        return None
    return meta.get(REPO_PATH_META_KEY) or None


def _record_repo_path(db_path: Path, repo_path: str) -> None:
    """Stamp the indexed repo's resolved path into CBM store_meta (H3)."""
    con = sqlite3.connect(db_path)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(store_meta)")]
        if not cols:
            con.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            cols = ["key", "value"]
        if len(cols) < 2:
            return
        # 列名来自 db 自身 PRAGMA——标识符不能参数化，内插前按 SQLite
        # 双引号规则转义（畸形列名含引号时不产生语法错/注入面）
        c0 = str(cols[0]).replace('"', '""')
        c1 = str(cols[1]).replace('"', '""')
        con.execute(
            f'INSERT OR REPLACE INTO store_meta ("{c0}", "{c1}") VALUES (?, ?)',
            (REPO_PATH_META_KEY, repo_path),
        )
        con.commit()
    finally:
        con.close()


def cbm_version(timeout: int = 30) -> str | None:
    """#144 A 件：现行 CBM exe 版本（如 "0.12.1"）；exe 缺失/查询失败 → None 诚实。

    `codebase-memory-mcp --version` 输出形如 "codebase-memory-mcp 0.12.1"
    ——取尾段版本号。溯源写入 meta.cbm_version（etl），status 消费对账。
    不做进程内缓存：CLI 每调用新进程，etl/status 单进程各调一次——
    缓存零收益，而模块级可变 dict 违反模块状态纪律（test_module_scope）。
    """
    try:
        exe = find_cbm()
    except FileNotFoundError:
        return None
    result = procs.run_tree([str(exe), "--version"], timeout=timeout)
    if not result["timed_out"] and result["returncode"] == 0:
        parts = (result["stdout"] or "").strip().split()
        return parts[-1] if parts else None
    return None


def run_cli(args: list[str], timeout: int = 3600, cache_dir: Path | None = None) -> dict:
    exe = find_cbm()
    # 缓存目录对齐：CBM 子进程读同一 CBM_CACHE_DIR 环境变量；per-repo 默认
    # （<repo>/.vrp/cache）不在 CBM 自身的默认面里——必须显式注入子进程 env，
    # 否则 vrp 侧 cache_dir(repo) 与 CBM 实际写库位置漂移（R-AJ 面）。
    # env 已显式设置时注入同值（恒等）；未设置时注入 per-repo 解析值。
    env = None
    if cache_dir is not None:
        env = {**os.environ, "CBM_CACHE_DIR": str(cache_dir)}
    # R-AI: 树杀超时（procs.run_tree，#84 孙进程孤儿纪律）+ 超时统一转
    # RuntimeError——裸 subprocess.run 超时泄漏 TimeoutExpired，穿透
    # mcp _guard 捕获元组炸 server，且 test_impact 的 except RuntimeError
    # （docstring "never a gate"）接不住，freeze 整体死于 best-effort 步骤。
    result = procs.run_tree([str(exe), "cli", *args], timeout=timeout, env=env)
    if result["timed_out"]:
        raise RuntimeError(
            f"cbm cli timed out after {timeout}s: {' '.join(args)}\n"
            f"stdout: {result['stdout'][-2000:]}\nstderr: {result['stderr'][-2000:]}"
        )
    if result["returncode"] != 0:
        raise RuntimeError(
            f"cbm cli failed ({result['returncode']}): {' '.join(args)}\n"
            f"stdout: {result['stdout'][-2000:]}\nstderr: {result['stderr'][-2000:]}"
        )
    return _parse_json_stdout(result["stdout"])


def _parse_json_stdout(stdout: str) -> dict:
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    raise RuntimeError(f"no JSON object in cbm stdout: {stdout[:500]}")


def index_repository(repo: Path, name: str, reindex: bool = False, timeout: int = 3600) -> dict:
    """S1 索引：恒调 CBM CLI（CBM 自身增量刷新）。

    R6' 病根五（dogfood 抓出）：旧版缓存 db 存在即 "reused" 短路、从不重扫——
    仓库演进后陈旧 CBM 内容被 etl 盖上当前 git_head，M4 新鲜度闸门被击穿
    （facts.git_head=37d1c6f 而零 R4'-R6' 符号）。reindex 参数保留 API 兼容
    （短路已取消，两者等价——恒增量刷新）。溯源护栏保留（#81）：缓存 db
    溯源缺失/异仓时标注 rebuild_reason 提示，不再静默。
    """
    repo_path = str(Path(repo).resolve())
    cdir = cache_dir(repo_path)
    cdir.mkdir(parents=True, exist_ok=True)
    rebuild_reason = None
    db = find_cbm_db(name, repo_path)
    if db is not None:
        recorded = _recorded_repo_path(db)
        if recorded is None:
            rebuild_reason = "unknown-source"
        elif recorded != repo_path:
            rebuild_reason = "repo-path-mismatch"
    result = run_cli(
        ["index_repository", "--repo-path", str(repo), "--name", name],
        timeout=timeout,
        cache_dir=cdir,
    )
    project = str(result.get("project") or name)
    if "/" in project or "\\" in project:
        # CBM 报告的 project 名直接拼 cache 路径——含分隔符会写出
        # cache 子目录（路径逃逸面），宁可拒绝也不猜测
        raise RuntimeError(f"cbm reported unsafe project name: {project!r}")
    db = cdir / f"{project}.db"
    result["status"] = "indexed"
    result["project"] = project
    result["db"] = str(db)
    if not db.exists():
        raise RuntimeError(f"cbm reported success but db is missing: {db}")
    _record_repo_path(db, repo_path)
    if rebuild_reason:
        result["rebuild_reason"] = rebuild_reason
        result["note"] = (
            f"cache db '{name}.db' belonged to another repo or lacked provenance "
            f"({rebuild_reason}); re-indexed"
        )
    return result


CBM_SCHEMA_CONTRACT: dict[str, tuple[str, ...]] = {
    "nodes": ("id", "project", "label", "name", "qualified_name", "file_path", "start_line", "end_line", "properties"),
    "edges": ("project", "source_id", "target_id", "type", "properties"),
    "index_coverage": ("project", "rel_path", "kind", "detail"),
    "file_hashes": ("project", "rel_path", "sha256"),
    "store_meta": (),
}


def verify_cbm_schema(db_path: Path) -> None:
    con = dbpath.ro_connect(db_path)
    try:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        problems: list[str] = []
        for table, columns in CBM_SCHEMA_CONTRACT.items():
            if table not in tables:
                problems.append(f"missing table {table}")
                continue
            if not columns:
                continue
            present = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
            missing = [column for column in columns if column not in present]
            if missing:
                problems.append(f"table {table} missing columns {missing}")
        if problems:
            raise RuntimeError(
                "CBM store schema drift (downgrade or foreign db): "
                + "; ".join(problems)
                + f" - re-index with 'vrp index <repo>' against the current CBM version: {db_path}"
            )
    finally:
        con.close()


def read_store_meta(db_path: Path) -> dict:
    con = dbpath.ro_connect(db_path)
    try:
        cur = con.execute("SELECT * FROM store_meta")
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
    finally:
        con.close()
    if len(cols) < 2:
        raise RuntimeError(f"unexpected store_meta schema: {cols}")
    meta = {}
    for row in rows:
        meta[str(row[0])] = str(row[1]) if row[1] is not None else ""
    if "db_uid" not in meta:
        raise RuntimeError(f"store_meta/db_uid missing - not a CBM database: {db_path}")
    return meta


def connect_ro(db_path: Path) -> sqlite3.Connection:
    con = dbpath.ro_connect(db_path)
    con.row_factory = sqlite3.Row
    return con

# -*- coding: utf-8 -*-
"""s7 并发 run 互踩防线：importlinter 配置文件 pid 隔离。

互踩场景（#291 排除记档理论洞，本批收偿）：同仓两 vrp 进程并发 enforce 时
共享 repo/.vrp/importlinter.ini 同路径——A 写→B 覆写→A 的 lint-imports 读到
B 的契约配置（错乱执法）。修复=config 文件名带 pid（同 facts.db.tmp-<pid>
原子写先例），进程互不覆写。
"""
import json
import sqlite3
from pathlib import Path

import pytest

from vrp import s7_enforce

SCHEMA = Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql"

STRUCTURE = json.dumps(
    {
        "modules": [
            {"module_id": "core-mod", "name": "核心", "responsibility": "算", "symbol_fids": ["f1"], "layer": "core"},
            {"module_id": "iface-mod", "name": "接口", "responsibility": "面", "symbol_fids": ["f2"], "layer": "interface"},
        ],
        "layers": [
            {"name": "core", "may_depend_on": []},
            {"name": "interface", "may_depend_on": ["core"]},
        ],
    },
    ensure_ascii=False,
)


def _mk_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".vrp").mkdir(parents=True)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f1', 'p', 'pkgcore.s0.a', 'Function', 'a', 'pkgcore/s0.py', 1, 4, 'h')"
    )
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f2', 'p', 'pkgiface.cli.c', 'Function', 'c', 'pkgiface/cli.py', 1, 2, 'h')"
    )
    con.execute("INSERT INTO meta (key, value) VALUES ('git_head', '')")
    con.execute(
        "INSERT INTO structure (payload_json, status, created_at) VALUES (?, 'active', 't')",
        (STRUCTURE,),
    )
    con.commit()
    con.close()
    (repo / "pkgcore").mkdir()
    (repo / "pkgcore" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkgcore" / "s0.py").write_text(
        "def a():\n    import pkgiface.cli as _cli\n\n    return 1\n", encoding="utf-8"
    )
    (repo / "pkgiface").mkdir()
    (repo / "pkgiface" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkgiface" / "cli.py").write_text("def c():\n    return 3\n", encoding="utf-8")
    return repo


def test_run_config_pid_isolated_concurrent_safe(tmp_path, monkeypatch):
    """两 pid 顺序 run：config 名各带各 pid 互不覆写，用后各自清理。

    修复前同路径同名单文件——B 覆写 A 的契约配置（错乱执法根因）。
    """
    repo = _mk_repo(tmp_path)
    seen: list[str] = []

    def fake_exec(bin_path, repo_, config, timeout):
        seen.append(Path(config).name)
        return 0, ""

    monkeypatch.setattr(s7_enforce, "find_import_linter", lambda: "fake-lint-imports")
    monkeypatch.setattr(s7_enforce, "_execute", fake_exec)
    for pid in (111, 222):
        monkeypatch.setattr("os.getpid", lambda p=pid: p)
        con = sqlite3.connect(repo / ".vrp" / "facts.db")
        try:
            out = s7_enforce.run(repo, con)
        finally:
            con.close()
        assert out["status"] == "ok"
    assert seen == ["importlinter-111.ini", "importlinter-222.ini"]
    assert not (repo / ".vrp" / "importlinter-111.ini").exists()
    assert not (repo / ".vrp" / "importlinter-222.ini").exists()

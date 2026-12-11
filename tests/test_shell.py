"""Y24 vrp shell：TTY 门 + 预置查询模板命名空间（免真 CBM）。

夹具形态：executescript facts_schema.sql 建 facts.db（repair/xrepo 测试
同模式）——REPL 交互面（code.interact）不可自动化，测试锁三面：TTY
门（chat 先例语义：管道模式诚实退出 rc=1）、命名空间模板直调（真
SQL 对真 schema）、cli 接线（parse→cmd→run_shell 的门路径）。
"""

import sqlite3
from pathlib import Path

import pytest

from vrp import cli, dbpath, shell

SCHEMA = (Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql").read_text(encoding="utf-8")


def _mk_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    (repo / ".vrp").mkdir(parents=True)
    return repo


def _mk_facts(repo: Path) -> Path:
    facts = repo / ".vrp" / "facts.db"
    con = sqlite3.connect(facts)
    try:
        con.executescript(SCHEMA)
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line)"
            " VALUES ('f1', 'p', 'vrp.cli:cmd_run', 'cmd_run', 'cmd_run', 'vrp/cli.py', 1, 9)"
        )
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line)"
            " VALUES ('f2', 'p', 'vrp.procs:run_tree', 'run_tree', 'run_tree', 'vrp/procs.py', 10, 20)"
        )
        con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES ('f1', 'f2', 'CALLS', 'x')")
        con.execute(
            "INSERT INTO slices (slice_id, name, summary, payload_json, status)"
            " VALUES ('sl-1', 'demo', 's', '{}', 'active')"
        )
        con.execute("INSERT INTO structure (payload_json, status) VALUES ('{\"modules\": []}', 'active')")
        con.commit()
    finally:
        con.close()
    return facts


def test_shell_pipe_mode_honest_exit(tmp_path):
    """管道模式：诚实退出 rc=1 + 指路 MCP（chat 先例语义）。"""
    with pytest.raises(SystemExit) as exc:
        shell.run_shell(_mk_repo(tmp_path), isatty=False)
    assert "TTY" in str(exc.value)
    assert "vrp mcp" in str(exc.value)


def test_shell_cli_gate(tmp_path, capsys):
    """cli 接线：parse→cmd_shell→run_shell 的门路径（pytest 下非 TTY）。"""
    repo = _mk_repo(tmp_path)
    _mk_facts(repo)
    with pytest.raises(SystemExit) as exc:
        cli.main(["shell", str(repo)])
    assert "TTY" in str(exc.value)
    assert "not supported" in str(exc.value)


def test_shell_missing_facts(tmp_path):
    """TTY 达标但 facts.db 缺失：诚实指路 'vrp run'。"""
    repo = _mk_repo(tmp_path)
    with pytest.raises(SystemExit) as exc:
        shell.run_shell(repo, isatty=True)
    assert "facts.db missing" in str(exc.value)
    assert "vrp run" in str(exc.value)


def test_shell_namespace_helpers(tmp_path):
    """预置查询模板直调：真 SQL 对真 schema 全绿（REPL 的实际能力面）。"""
    repo = _mk_repo(tmp_path)
    _mk_facts(repo)
    con = dbpath.ro_connect(repo / ".vrp" / "facts.db")
    try:
        ns = shell.build_namespace(con, repo)
        assert ns["repo"] == repo
        tables = dict(ns["tables"]())
        assert tables["symbols"] == 2
        assert tables["edges"] == 1
        assert ns["q"]("SELECT count(*) FROM symbols")[0][0] == 2
        assert ns["sym"]("run_tree")[0][0] == "f2"
        assert ns["sym"]("cmd_run")[0][1] == "vrp.cli:cmd_run"
        assert ns["callers"]("run_tree")[0][0] == "vrp.cli:cmd_run"
        assert ns["callees"]("cmd_run")[0][0] == "vrp.procs:run_tree"
        assert next(col[1] for col in ns["schema"]("symbols")) == "fid"
        assert ns["slices"]()[0][0] == "sl-1"
        assert ns["structure"]()[0][2] == '{"modules": []}'
    finally:
        con.close()


def test_banner_lists_paths_and_help(tmp_path):
    """#370 清偿席 0.0294：_banner 拼装——repo/facts 双路径+帮助面入横幅。"""
    repo = _mk_repo(tmp_path)
    facts = repo / ".vrp" / "facts.db"
    text = shell._banner(repo, facts)
    assert str(repo) in text and str(facts) in text
    assert "vrp shell" in text and "helpers (try these):" in text
    assert "q(sql, *params)" in text

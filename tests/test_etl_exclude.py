"""X22 件 B：ETL --exclude 排除面测试。

- exclude=None：stats 面零变化（无 excluded_* 键——同 facts.db 字节级
  同产物红线的面级对偶，FF1 同裁决）
- 排除激活：命中文件符号不装载（早退先于 definition_hash 盘 I/O）、
  excluded_symbols/excluded_edges 审计计数、边族级联（触排除端的整边
  归 excluded，不计 dangling——排除≠悬挂语义分开）
- 追溯移除：先无排除收录 → 再排除重跑 → 旧符号消失（增量不可达——
  exclude 激活一律全量重建，fallback 注记明示）
- CLI 两面：'vrp etl --exclude'（--json 机读）与 'vrp run --exclude'
  穿线（D2 两面裁决）
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from vrp import etl, excludes

SYM_FILES = ("a.py", "gen/x.py")


def _mk_cbm(db):
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT)")
    con.executemany("INSERT INTO store_meta VALUES (?,?)", [("db_uid", "uid-1"), ("mutation_gen", "7")])
    con.execute(
        "CREATE TABLE nodes (id INTEGER PRIMARY KEY, project TEXT, label TEXT, name TEXT,"
        " qualified_name TEXT, file_path TEXT, start_line INT, end_line INT, properties TEXT)"
    )
    # a.py 两符号 + gen/x.py 两符号（排除面）
    con.execute("INSERT INTO nodes VALUES (1,'proj','Function','fa','p.fa','a.py',1,2,'{}')")
    con.execute("INSERT INTO nodes VALUES (2,'proj','Function','fb','p.fb','a.py',4,5,'{}')")
    con.execute("INSERT INTO nodes VALUES (3,'proj','Variable','jx','p.jx','gen/x.py',1,1,'{}')")
    con.execute("INSERT INTO nodes VALUES (4,'proj','Function','fx','p.fx','gen/x.py',3,4,'{}')")
    con.execute("CREATE TABLE edges (source_id INT, target_id INT, type TEXT, properties TEXT, project TEXT)")
    con.execute("INSERT INTO edges VALUES (1,2,'CALLS','{}','proj')")  # 双端保留
    con.execute("INSERT INTO edges VALUES (2,3,'CALLS','{}','proj')")  # 单端触排除
    con.execute("INSERT INTO edges VALUES (3,4,'CALLS','{}','proj')")  # 双端排除
    con.execute("CREATE TABLE index_coverage (project TEXT, rel_path TEXT, kind TEXT, detail TEXT)")
    con.execute("INSERT INTO index_coverage VALUES ('proj','a.py','ok','')")
    con.execute("INSERT INTO index_coverage VALUES ('proj','gen/x.py','ok','')")
    con.execute("CREATE TABLE file_hashes (project TEXT, rel_path TEXT, sha256 TEXT)")
    con.execute("INSERT INTO file_hashes VALUES ('proj','a.py','h1')")
    con.execute("INSERT INTO file_hashes VALUES ('proj','gen/x.py','h2')")
    con.commit()
    con.close()


@pytest.fixture
def cbm_repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "gen").mkdir(parents=True)
    (repo / "a.py").write_text("def fa():\n    return 1\n", encoding="utf-8")
    (repo / "gen" / "x.py").write_text("jx = 1\ndef fx():\n    return jx\n", encoding="utf-8")
    cbm = tmp_path / "proj.db"
    _mk_cbm(cbm)
    monkeypatch.setattr(etl.s1_cbm, "cbm_db_path", lambda name, repo=None: cbm)
    return repo


def _symbol_files(out_db) -> set:
    con = sqlite3.connect(out_db)
    try:
        return {r[0] for r in con.execute("SELECT DISTINCT file_path FROM symbols")}
    finally:
        con.close()


def test_exclude_none_face_unchanged(cbm_repo):
    """exclude=None 零变化钉：stats 无 excluded_* 键（面零变化红线）。"""
    out_db = cbm_repo / ".vrp" / "facts.db"
    stats = etl.run_etl(cbm_repo, "proj", out_db=out_db)
    assert "excluded_symbols" not in stats
    assert "excluded_edges" not in stats
    assert stats["symbols"] == 4
    assert stats["edges"] == 3
    assert _symbol_files(out_db) == set(SYM_FILES)


def test_exclude_filters_symbols_and_edges(cbm_repo):
    """排除激活：gen/** 符号不装载、边级联 excluded 计数（≠dangling）。"""
    out_db = cbm_repo / ".vrp" / "facts.db"
    filt = excludes.compile_excludes(["gen/**"])
    assert filt is not None
    assert filt.match("gen/x.py") and not filt.match("a.py")
    stats = etl.run_etl(cbm_repo, "proj", out_db=out_db, exclude=filt)
    assert stats["symbols"] == 2
    assert stats["excluded_symbols"] == 2
    assert stats["edges"] == 1  # 仅 1→2
    assert stats["excluded_edges"] == 2  # 2→3 与 3→4
    assert stats["dangling_edges"] == 0  # 排除≠悬挂
    assert _symbol_files(out_db) == {"a.py"}


def test_exclude_active_but_zero_hits_still_counts_face(cbm_repo):
    """激活但零命中：excluded_* 键仍出现（0）——激活即审计，非命中才出现。"""
    out_db = cbm_repo / ".vrp" / "facts.db"
    filt = excludes.compile_excludes(["nomatch/**"])
    stats = etl.run_etl(cbm_repo, "proj", out_db=out_db, exclude=filt)
    assert stats["excluded_symbols"] == 0
    assert stats["excluded_edges"] == 0
    assert stats["symbols"] == 4
    assert _symbol_files(out_db) == set(SYM_FILES)


def test_exclude_retro_removes_previously_ingested(cbm_repo):
    """追溯移除：先无排除收录 gen → 再排除重跑 → gen 符号消失且无悬挂
    残留（增量不可达的语义由全量兑现，fallback 注记明示）。"""
    out_db = cbm_repo / ".vrp" / "facts.db"
    etl.run_etl(cbm_repo, "proj", out_db=out_db)
    assert _symbol_files(out_db) == set(SYM_FILES)
    filt = excludes.compile_excludes(["gen/**"])
    stats = etl.run_etl(cbm_repo, "proj", out_db=out_db, exclude=filt)
    assert stats["mode"] == "full"
    assert "exclude active" in stats["incremental_fallback"]
    assert _symbol_files(out_db) == {"a.py"}
    con = sqlite3.connect(out_db)
    try:
        dangling = con.execute(
            "SELECT COUNT(*) FROM edges WHERE src_fid NOT IN (SELECT fid FROM symbols)"
            " OR dst_fid NOT IN (SELECT fid FROM symbols)"
        ).fetchone()[0]
        assert dangling == 0  # 排除符号的旧边不得残留成悬挂
    finally:
        con.close()


def test_cli_etl_exclude_json(cbm_repo, capsys):
    """CLI 面：'vrp etl --exclude'（可重复）→ 机读审计计数。"""
    from vrp.cli import main as cli_main

    rc = cli_main(["etl", str(cbm_repo), "--exclude", "gen/**", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["symbols"] == 2
    assert data["excluded_symbols"] == 2
    assert data["excluded_edges"] == 2
    assert "exclude active" in data["incremental_fallback"]


def test_cmd_run_threads_exclude(cbm_repo, monkeypatch, capsys):
    """run 面 --exclude 穿线（D2 两面裁决）：cmd_run → _run_pipeline →
    run_etl——ExcludeFilter 实例语义正确（gen 命中、a.py 不命中）。"""
    from vrp import cli, s0_precheck, s1_cbm, xcheck

    monkeypatch.setattr(
        s0_precheck,
        "precheck",
        lambda r: {"repo": str(r), "name": r.name, "git": {"head": "h" * 40}, "commands": {}, "content_repo": {"detected": False}},
    )
    monkeypatch.setattr(s1_cbm, "index_repository", lambda r, name, reindex=False: {"status": "ok"})
    seen = {}

    def fake_etl(r, name, exclude=None):
        seen["exclude"] = exclude
        return {"status": "ok", "symbols": 2}

    monkeypatch.setattr(cli.etl_mod, "run_etl", fake_etl)
    monkeypatch.setattr(xcheck, "run_xcheck", lambda r, db, reindex=False: {"status": "ok"})
    rc = cli.main(["run", str(cbm_repo), "--exclude", "gen/**"])
    assert rc == 0
    capsys.readouterr()
    assert seen["exclude"] is not None
    assert seen["exclude"].match("gen/x.py")
    assert not seen["exclude"].match("a.py")

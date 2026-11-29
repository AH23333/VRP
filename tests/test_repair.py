"""L13 vrp repair：诊断序列 + 容损重建执行臂（monkeypatch run_etl 免真 CBM）。

夹具形态：直接 executescript facts_schema.sql 建 facts.db（xrepo 测试同
模式）——diagnose 面不依赖 CBM；rebuild 面用假 run_etl（真实 CBM 外呼
属 deep 面，quick 不触网不触外部工具）。
"""

import json
import sqlite3
from pathlib import Path

from vrp import cli, repair

SCHEMA = (Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql").read_text(encoding="utf-8")


def _mk_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".vrp").mkdir(parents=True)
    return repo


def _mk_facts(repo: Path, *, with_meta: bool = True, with_decision: bool = True) -> Path:
    facts = repo / ".vrp" / "facts.db"
    con = sqlite3.connect(facts)
    try:
        con.executescript(SCHEMA)
        if with_meta:
            con.execute("INSERT INTO meta (key, value) VALUES ('etl_at', '2026-11-29T00:00:00Z')")
        if with_decision:
            con.execute(
                "INSERT INTO decisions (kind, target_id, decision, note) VALUES ('dismissal', 'f1', 'dismissed', 'n')"
            )
        con.commit()
    finally:
        con.close()
    return facts


def _fake_run_etl_factory(calls: list[int]):
    """假 etl.run_etl：从 schema 建出健康 facts.db（IF NOT EXISTS 幂等——
    第二遍保住回植行）；计数进 calls 供两遍断言。"""

    def fake(repo, cbm_name, out_db=None, full=False):
        calls.append(1)
        facts = repo / ".vrp" / "facts.db"
        con = sqlite3.connect(facts)
        try:
            con.executescript(SCHEMA)
            con.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('etl_at', '2026-11-29T00:00:00Z')")
            con.commit()
        finally:
            con.close()
        return {"mode": "full", "symbols": 1, "edges": 0}

    return fake


def test_diagnose_healthy(tmp_path, capsys):
    repo = _mk_repo(tmp_path)
    _mk_facts(repo)
    assert cli.main(["repair", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "verdict  : healthy" in out
    assert "no repair needed" in out


def test_diagnose_healthy_json_face(tmp_path, capsys):
    repo = _mk_repo(tmp_path)
    _mk_facts(repo)
    assert cli.main(["repair", str(repo), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "healthy"
    assert payload["issues"] == []
    assert payload["tables"]["decisions"] == {"status": "ok", "rows": 1}
    assert payload["missing_tables"] == []


def test_diagnose_missing(tmp_path, capsys):
    repo = _mk_repo(tmp_path)
    assert cli.main(["repair", str(repo)]) == 1
    out = capsys.readouterr().out
    assert "verdict  : missing" in out
    assert "vrp index" in out


def test_diagnose_unreadable_garbage_file(tmp_path, capsys):
    repo = _mk_repo(tmp_path)
    facts = repo / ".vrp" / "facts.db"
    facts.write_bytes(b"this is not a sqlite database at all" * 16)
    result = repair.diagnose(repo)
    assert result["verdict"] == "unreadable"
    assert any("--rebuild" in issue for issue in result["issues"])
    assert cli.main(["repair", str(repo)]) == 1


def test_diagnose_schema_drift_dropped_table(tmp_path, capsys):
    repo = _mk_repo(tmp_path)
    facts = _mk_facts(repo)
    con = sqlite3.connect(facts)
    con.execute("DROP TABLE edges")
    con.commit()
    con.close()
    assert cli.main(["repair", str(repo)]) == 1
    out = capsys.readouterr().out
    assert "verdict  : degraded" in out
    assert "edges" in out
    result = repair.diagnose(repo)
    assert result["missing_tables"] == ["edges"]
    assert result["tables"]["edges"] == {"status": "missing", "rows": None}


def test_diagnose_meta_etl_at_missing(tmp_path, capsys):
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, with_meta=False)
    assert cli.main(["repair", str(repo)]) == 1
    result = repair.diagnose(repo)
    assert result["verdict"] == "degraded"
    assert any("etl_at" in issue for issue in result["issues"])


def test_rebuild_salvages_owned_tables_two_pass(tmp_path, capsys, monkeypatch):
    """降级库（DROP edges）--rebuild：备份+抢救 owned+两遍 run_etl+回植复验。"""
    repo = _mk_repo(tmp_path)
    facts = _mk_facts(repo)
    con = sqlite3.connect(facts)
    con.execute("DROP TABLE edges")
    con.commit()
    con.close()
    calls: list[int] = []
    monkeypatch.setattr(repair.etl, "run_etl", _fake_run_etl_factory(calls))
    assert cli.main(["repair", str(repo), "--rebuild", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["pre_verdict"] == "degraded"
    assert payload["post_verdict"] == "healthy"
    assert payload["salvaged_rows"]["decisions"] == 1
    assert payload["rebuild_stats"] == {"mode": "full", "symbols": 1, "edges": 0}
    # 备份留档（坏原件含被 DROP 的库）+ wal/shm 无残留
    backup = Path(payload["backup"])
    assert backup.exists()
    assert backup.name.startswith("facts.db.repair-")
    assert backup.name.endswith(".bak")
    assert not (repo / ".vrp" / "facts.db-wal").exists()
    # 两遍断言：回植后必须再跑一遍（F2 复验走生产路径）
    assert len(calls) == 2
    # 抢救行真的活在术后库里
    con = sqlite3.connect(facts)
    assert con.execute("SELECT count(*) FROM decisions").fetchone()[0] == 1
    con.close()
    # 术后诊断 healthy
    assert repair.diagnose(repo)["verdict"] == "healthy"


def test_rebuild_unreadable_file_honest_loss(tmp_path, capsys, monkeypatch):
    """垃圾文件 --rebuild：零抢救（unsalvageable 全列）+单遍重建+术后 healthy。"""
    repo = _mk_repo(tmp_path)
    facts = repo / ".vrp" / "facts.db"
    facts.write_bytes(b"garbage bytes not a database" * 32)
    calls: list[int] = []
    monkeypatch.setattr(repair.etl, "run_etl", _fake_run_etl_factory(calls))
    assert cli.main(["repair", str(repo), "--rebuild"]) == 0
    out = capsys.readouterr().out
    assert "pre-verdict  : unreadable" in out
    assert "salvaged     : nothing" in out
    assert "decisions" in out  # unsalvageable 列表诚实点名
    assert "post-verdict : healthy" in out
    assert len(calls) == 1  # 无抢救行 -> 无第二遍
    payload_backup = sorted((repo / ".vrp").glob("facts.db.repair-*.bak"))
    assert len(payload_backup) == 1


def test_rebuild_missing_db_builds_fresh(tmp_path, capsys, monkeypatch):
    """缺库 --rebuild：无备份无抢救，直接重建（与 missing 诊断的指引闭环）。"""
    repo = _mk_repo(tmp_path)
    calls: list[int] = []
    monkeypatch.setattr(repair.etl, "run_etl", _fake_run_etl_factory(calls))
    assert cli.main(["repair", str(repo), "--rebuild", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["backup"] is None
    assert payload["salvaged_rows"] == {}
    assert payload["post_verdict"] == "healthy"
    assert len(calls) == 1
    assert (repo / ".vrp" / "facts.db").exists()


def test_rebuild_missing_cbm_index_honest_error(tmp_path, capsys, monkeypatch):
    """run_etl 抛 FileNotFoundError（CBM 索引缺失）→ cli error 面 rc=1。"""

    def boom(repo, cbm_name, out_db=None, full=False):
        raise FileNotFoundError(f"CBM db not found for project '{cbm_name}'")

    repo = _mk_repo(tmp_path)
    _mk_facts(repo)
    monkeypatch.setattr(repair.etl, "run_etl", boom)
    assert cli.main(["repair", str(repo), "--rebuild"]) == 1
    assert "CBM db not found" in capsys.readouterr().err
    # 坏库已备份留档（备份先于重建，取证不丢）
    assert sorted((repo / ".vrp").glob("facts.db.repair-*.bak"))


def test_expected_tables_match_schema_and_owned_subset():
    """对账面：EXPECTED_TABLES == schema 建表全集；OWNED_TABLES 是其子集。"""
    assert "meta" in repair.EXPECTED_TABLES
    assert "edges" in repair.EXPECTED_TABLES
    assert "sqlite_sequence" not in repair.EXPECTED_TABLES
    assert set(repair.etl.OWNED_TABLES) <= set(repair.EXPECTED_TABLES)


def test_cli_repair_parser_wiring():
    parser = cli.build_parser()
    args = parser.parse_args(["repair", ".", "--rebuild", "--cbm-name", "x"])
    assert args.func is cli.cmd_repair
    assert args.rebuild is True
    assert args.cbm_name == "x"

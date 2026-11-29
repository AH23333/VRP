"""H3: CBM cache is addressed by project name only - reuse must be guarded
by the repo path recorded in store_meta, never silent."""

from __future__ import annotations

import os
import sqlite3

import pytest

from vrp import s1_cbm


@pytest.fixture()
def cache(tmp_path, monkeypatch):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    monkeypatch.setenv("CBM_CACHE_DIR", str(cache_dir))
    return cache_dir


def _fake_cbm(db_path, calls):
    """Mimic the CBM binary: each run rebuilds the db from scratch with a
    store_meta that has no vrp provenance row."""

    def fake(args, timeout=3600, cache_dir=None):
        calls.append(args)
        db_path.unlink(missing_ok=True)
        con = sqlite3.connect(db_path)
        con.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT)")
        con.execute("INSERT INTO store_meta VALUES ('db_uid', 'uid-1')")
        con.commit()
        con.close()
        return {"ok": True}

    return fake


def _mk_repo(tmp_path, parent, name="proj"):
    repo = tmp_path / parent / name
    repo.mkdir(parents=True)
    return repo


def _stamp(db_path, repo_path, uid):
    """A vrp-indexed db: store_meta with db_uid + repo provenance stamp."""
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE IF NOT EXISTS store_meta (key TEXT PRIMARY KEY, value TEXT)")
    con.executemany(
        "INSERT OR REPLACE INTO store_meta VALUES (?,?)",
        [("db_uid", uid), (s1_cbm.REPO_PATH_META_KEY, str(repo_path))],
    )
    con.commit()
    con.close()


def test_same_name_different_repo_rebuilds(tmp_path, cache, monkeypatch):
    db = cache / "proj.db"
    calls: list = []
    monkeypatch.setattr(s1_cbm, "run_cli", _fake_cbm(db, calls))
    repo_a = _mk_repo(tmp_path, "a")
    repo_b = _mk_repo(tmp_path, "b")

    r1 = s1_cbm.index_repository(repo_a, "proj")
    assert r1["status"] == "indexed" and len(calls) == 1
    assert s1_cbm._recorded_repo_path(db) == str(repo_a.resolve())

    r3 = s1_cbm.index_repository(repo_b, "proj")
    assert r3["status"] == "indexed", "same-name different repo must NOT be reused"
    assert len(calls) == 2
    assert r3["rebuild_reason"] == "repo-path-mismatch"
    assert "re-indexed" in r3["note"]
    assert s1_cbm._recorded_repo_path(db) == str(repo_b.resolve())


def test_same_repo_second_call_refreshes(tmp_path, cache, monkeypatch):
    """R6' 病根五：reused 短路取消——同仓二次调用必须恒走 CBM 增量刷新。
    （旧语义 reused 不重扫，仓库演进后陈旧 CBM 内容被 etl 盖新鲜 git_head，
    M4 被击穿——dogfood 实证 facts.git_head=37d1c6f 而零 R4'-R6' 符号。）"""
    db = cache / "proj.db"
    calls: list = []
    monkeypatch.setattr(s1_cbm, "run_cli", _fake_cbm(db, calls))
    repo = _mk_repo(tmp_path, "a")

    s1_cbm.index_repository(repo, "proj")
    r2 = s1_cbm.index_repository(repo, "proj")
    assert r2["status"] == "indexed", "同仓二次调用必须重扫（CBM 自身增量）"
    assert len(calls) == 2
    assert "rebuild_reason" not in r2


def test_old_db_without_provenance_rebuilds(tmp_path, cache, monkeypatch):
    db = cache / "proj.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO store_meta VALUES ('db_uid', 'legacy')")
    con.commit()
    con.close()

    calls: list = []
    monkeypatch.setattr(s1_cbm, "run_cli", _fake_cbm(db, calls))
    repo = _mk_repo(tmp_path, "a")
    r = s1_cbm.index_repository(repo, "proj")
    assert r["status"] == "indexed", "legacy db without provenance must be treated as unknown"
    assert r["rebuild_reason"] == "unknown-source"


def test_cbm_renamed_project_uses_returned_project(tmp_path, cache, monkeypatch):
    """Dogfood 2026-11-04: CBM may ignore --name and derive the project from the
    repo path (observed in a workspace context). index_repository must consume
    the returned project and locate the db accordingly."""
    slug_db = cache / "D-path-slug-proj.db"
    calls: list = []

    def fake(args, timeout=3600, cache_dir=None):
        calls.append(args)
        con = sqlite3.connect(slug_db)
        con.execute("CREATE TABLE IF NOT EXISTS store_meta (key TEXT PRIMARY KEY, value TEXT)")
        con.execute("INSERT OR REPLACE INTO store_meta VALUES ('db_uid', 'uid-1')")
        con.commit()
        con.close()
        return {"ok": True, "project": "D-path-slug-proj"}

    monkeypatch.setattr(s1_cbm, "run_cli", fake)
    repo = _mk_repo(tmp_path, "a")
    r = s1_cbm.index_repository(repo, "proj")
    assert r["status"] == "indexed"
    assert r["project"] == "D-path-slug-proj"
    assert r["db"] == str(slug_db)

    r2 = s1_cbm.index_repository(repo, "proj")
    assert r2["status"] == "indexed", "provenance fallback must find the renamed db（且恒增量刷新）"
    assert r2["project"] == "D-path-slug-proj"
    assert len(calls) == 2


def test_find_cbm_db_provenance_fallback(tmp_path, cache):
    repo = _mk_repo(tmp_path, "a")
    slug_db = cache / "D-path-slug-proj.db"
    con = sqlite3.connect(slug_db)
    con.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT)")
    con.executemany(
        "INSERT INTO store_meta VALUES (?,?)",
        [("db_uid", "uid-1"), (s1_cbm.REPO_PATH_META_KEY, str(repo.resolve()))],
    )
    con.commit()
    con.close()

    assert s1_cbm.find_cbm_db("proj", str(repo.resolve())) == slug_db
    assert s1_cbm.find_cbm_db("proj", str((_mk_repo(tmp_path, "b")).resolve())) is None


def test_run_etl_resolves_renamed_project(tmp_path, cache):
    """ETL must filter nodes by the actual CBM project (db stem), not the name hint."""
    from vrp import etl

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("def old():\n    return 1\n", encoding="utf-8")
    project = "D-path-slug-repo"
    slug_db = cache / f"{project}.db"
    con = sqlite3.connect(slug_db)
    con.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT)")
    con.executemany(
        "INSERT INTO store_meta VALUES (?,?)",
        [("db_uid", "uid-1"), (s1_cbm.REPO_PATH_META_KEY, str(repo.resolve()))],
    )
    con.execute(
        "CREATE TABLE nodes (id INTEGER PRIMARY KEY, project TEXT, label TEXT, name TEXT,"
        " qualified_name TEXT, file_path TEXT, start_line INT, end_line INT, properties TEXT)"
    )
    con.execute(
        f"INSERT INTO nodes VALUES (1,'{project}','Function','old','p.a.old','a.py',1,2,'{{}}')"
    )
    con.execute("CREATE TABLE edges (source_id INT, target_id INT, type TEXT, properties TEXT, project TEXT)")
    con.execute("CREATE TABLE index_coverage (project TEXT, rel_path TEXT, kind TEXT, detail TEXT)")
    con.execute(f"INSERT INTO index_coverage VALUES ('{project}','a.py','ok','')")
    con.execute("CREATE TABLE file_hashes (project TEXT, rel_path TEXT, sha256 TEXT)")
    con.commit()
    con.close()

    stats = etl.run_etl(repo, "repo")
    assert stats["symbols"] == 1, "ETL must resolve the renamed project via provenance"
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT qualified_name FROM symbols").fetchall() == [("p.a.old",)]
    # #262：facts 命名空间锚 cbm_name（ns），不锚 CBM 库文件名 stem
    assert con.execute("SELECT DISTINCT project FROM symbols").fetchall() == [("repo",)]
    con.close()


def test_record_repo_path_survives_quote_bearing_column(tmp_path):
    """R-D C4：畸形 store_meta 列名含引号——SQLite 标识符转义不产生语法错。"""
    db = tmp_path / "weird.db"
    con = sqlite3.connect(db)
    con.execute('CREATE TABLE store_meta ("we""ird" TEXT PRIMARY KEY, v TEXT NOT NULL)')
    con.execute('INSERT INTO store_meta VALUES ("db_uid", "u1")')
    con.commit()
    con.close()
    s1_cbm._record_repo_path(db, str(tmp_path))  # must not raise
    assert s1_cbm._recorded_repo_path(db) == str(tmp_path)


def test_index_repository_rejects_separator_in_project(tmp_path, cache, monkeypatch):
    """R-D C5：CBM 报告的 project 名含路径分隔符——拒绝（cache 子目录写/逃逸面）。"""
    calls: list = []

    def fake(args, timeout=3600, cache_dir=None):
        calls.append(args)
        return {"ok": True, "project": "evil/name"}

    monkeypatch.setattr(s1_cbm, "run_cli", fake)
    repo = _mk_repo(tmp_path, "a")
    with pytest.raises(RuntimeError, match="unsafe project name"):
        s1_cbm.index_repository(repo, "proj")
    assert not (cache / "evil").exists()


def test_find_cbm_db_prefers_freshest_stamped(tmp_path, cache):
    """Dogfood 2026-11-29 双库坑：legacy 与路径派生库并存且都带本仓溯源戳——
    必须取 mtime 最新（vrp index 刚写的库）。旧版盲偏好 legacy，etl 因此吃了
    pre-index 旧库内容（facts.file_hashes 两文件 STALE 实证）。"""
    repo = _mk_repo(tmp_path, "a").resolve()
    legacy = cache / "proj.db"
    derived = cache / "D-path-slug-proj.db"
    _stamp(legacy, repo, uid="uid-legacy")
    _stamp(derived, repo, uid="uid-derived")
    # 显式定序 mtime（文件系统时间戳粒度抖动不可依赖）
    os.utime(legacy, (1000.0, 1000.0))
    os.utime(derived, (2000.0, 2000.0))
    assert s1_cbm.find_cbm_db("proj", str(repo)) == derived
    # 新鲜度反转 → legacy 胜出（择库只认 mtime，不认文件名偏好）
    os.utime(legacy, (3000.0, 3000.0))
    assert s1_cbm.find_cbm_db("proj", str(repo)) == legacy


def test_find_cbm_db_blind_legacy_backcompat(tmp_path, cache):
    """无任何带戳候选时，legacy {name}.db 保持旧盲返回（back-compat）：
    外部 CBM 库无 vrp 戳=来源未知，H3 纪律下不静默越过。"""
    repo = _mk_repo(tmp_path, "a").resolve()
    legacy = cache / "proj.db"
    con = sqlite3.connect(legacy)
    con.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO store_meta VALUES ('db_uid', 'foreign')")
    con.commit()
    con.close()
    assert s1_cbm.find_cbm_db("proj", str(repo)) == legacy


def test_run_etl_dual_db_prefers_fresh(tmp_path, cache):
    """双库并存端到端：legacy 旧内容 + 派生库新内容（都带戳、派生库更新）——
    etl 必须吃新鲜库的符号，不是 legacy 旧库的（2026-11-29 dogfood 实坑回归钉）。"""
    from vrp import etl

    repo = tmp_path / "repo"
    repo.mkdir()
    legacy_project = "repo"
    derived_project = "D-path-slug-repo"

    def _mk_db(path, project, qn):
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT)")
        con.executemany(
            "INSERT INTO store_meta VALUES (?,?)",
            [("db_uid", f"uid-{project}"), (s1_cbm.REPO_PATH_META_KEY, str(repo.resolve()))],
        )
        con.execute(
            "CREATE TABLE nodes (id INTEGER PRIMARY KEY, project TEXT, label TEXT, name TEXT,"
            " qualified_name TEXT, file_path TEXT, start_line INT, end_line INT, properties TEXT)"
        )
        con.execute(
            f"INSERT INTO nodes VALUES (1,'{project}','Function','x','{qn}','a.py',1,2,'{{}}')"
        )
        con.execute("CREATE TABLE edges (source_id INT, target_id INT, type TEXT, properties TEXT, project TEXT)")
        con.execute("CREATE TABLE index_coverage (project TEXT, rel_path TEXT, kind TEXT, detail TEXT)")
        con.execute(f"INSERT INTO index_coverage VALUES ('{project}','a.py','ok','')")
        con.execute("CREATE TABLE file_hashes (project TEXT, rel_path TEXT, sha256 TEXT)")
        con.execute(f"INSERT INTO file_hashes VALUES ('{project}','a.py','{qn}')")
        con.commit()
        con.close()

    legacy = cache / f"{legacy_project}.db"
    derived = cache / f"{derived_project}.db"
    _mk_db(legacy, legacy_project, "p.old")
    _mk_db(derived, derived_project, "p.new")
    os.utime(legacy, (1000.0, 1000.0))
    os.utime(derived, (2000.0, 2000.0))

    stats = etl.run_etl(repo, legacy_project)
    assert stats["symbols"] == 1
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT qualified_name, project FROM symbols").fetchall() == [("p.new", "repo")]
    assert con.execute("SELECT hash FROM file_hashes").fetchall() == [("p.new",)]
    con.close()


def test_run_etl_namespace_stable_across_db_rename(tmp_path, cache):
    """#262 核心钉：CBM 择名翻转（库文件名变）不改 facts 命名空间——
    fid/qn/symbols.project 锚 cbm_name（ns）而非库文件名 stem。同一符号
    从两个不同命名的 CBM 库导出 fid/project/qn 全等；库轮换走 cbm_db_uid
    漂移闸自愈（增量→全量），命名空间零扰动。"""
    from vrp import etl

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")

    def _mk(path, project, uid):
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT)")
        con.executemany(
            "INSERT INTO store_meta VALUES (?,?)",
            [("db_uid", uid), (s1_cbm.REPO_PATH_META_KEY, str(repo.resolve()))],
        )
        con.execute(
            "CREATE TABLE nodes (id INTEGER PRIMARY KEY, project TEXT, label TEXT, name TEXT,"
            " qualified_name TEXT, file_path TEXT, start_line INT, end_line INT, properties TEXT)"
        )
        con.execute(
            f"INSERT INTO nodes VALUES (1,'{project}','Function','f','{project}.p.a.f','a.py',1,2,'{{}}')"
        )
        con.execute("CREATE TABLE edges (source_id INT, target_id INT, type TEXT, properties TEXT, project TEXT)")
        con.execute("CREATE TABLE index_coverage (project TEXT, rel_path TEXT, kind TEXT, detail TEXT)")
        con.execute(f"INSERT INTO index_coverage VALUES ('{project}','a.py','ok','')")
        con.execute("CREATE TABLE file_hashes (project TEXT, rel_path TEXT, sha256 TEXT)")
        con.execute(f"INSERT INTO file_hashes VALUES ('{project}','a.py','h1')")
        con.commit()
        con.close()

    legacy = cache / "proj.db"
    derived = cache / "D-path-slug-proj.db"
    _mk(legacy, "proj", "uid-legacy")
    _mk(derived, "D-path-slug-proj", "uid-derived")

    def _export(winner, loser, fresh):
        # mtime 定序择库（find_cbm_db 溯源池最新优先）；epoch 取远未来值
        # 避免与真实文件创建时间纠缠
        os.utime(winner, (3_000_000_000.0, 3_000_000_000.0))
        os.utime(loser, (2_000_000_000.0, 2_000_000_000.0))
        if fresh:
            (repo / ".vrp" / "facts.db").unlink(missing_ok=True)
        stats = etl.run_etl(repo, "proj")
        con = sqlite3.connect(repo / ".vrp" / "facts.db")
        row = con.execute("SELECT fid, project, qualified_name FROM symbols").fetchone()
        meta_ns = con.execute("SELECT value FROM meta WHERE key = 'cbm_project'").fetchone()[0]
        con.close()
        return row, stats, meta_ns

    r1, s1_stats, m1 = _export(legacy, derived, fresh=True)
    assert s1_stats["mode"] == "full"
    assert r1[1] == "proj" and r1[2] == "proj.p.a.f"
    # 第二轮：派生库胜出——uid 漂移闸自愈走全量，facts 命名空间不动
    r2, s2_stats, m2 = _export(derived, legacy, fresh=False)
    assert "cbm_db_uid drift" in s2_stats["incremental_fallback"]
    assert r1 == r2, "facts fid/qn 命名空间必须与 CBM 库文件名无关"
    assert m1 == m2 == "proj"

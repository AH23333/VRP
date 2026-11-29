"""T12（#254）：executive summary 一页纸（vrp brief）。

覆盖面：
- run_brief 罐头 facts 六 sections 断言（repo/codebase/debt/risk/governance/trend）；
- 趋势语义：首跑诚实无趋势（available=False）→ 改数据二跑出箭头
  （rising/falling/flat 词——ASCII 纪律，无箭头字符）；快照 append 进
  runtime_evidence caller_key='brief'（审计语义 append-only）；
- 空 facts 零除守卫（symbols=0 → density 0 不炸）+ files 兜底（meta 缺
  count_file_state → symbols 去重文件数）；
- CLI 接线：真 facts.db 文件端到端（缺库 SystemExit/face 面/--json 二跑
  flat）+ _face_brief 布局（ASCII/风险集中度/reading guide/无变化分支）。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vrp import brief as brief_mod
from vrp import cli

SCHEMA = Path(__file__).resolve().parent.parent / "vrp" / "schema" / "facts_schema.sql"


def _seed(con: sqlite3.Connection) -> None:
    """罐头 facts：4 符号/1 边/5 findings（P1x1+P2x3+P5x1，P5 无路径）/
    1 active+1 stale slice/1 active structure/2 tid 事务（1 提交 1 回滚）。"""
    con.executemany(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        [
            ("cbm_project", "dogfood"),
            ("git_head", "abcdef1234567890"),
            ("etl_at", "2026-11-29T00:00:00Z"),
            ("count_file_state", "3"),
        ],
    )
    con.executemany(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path)"
        " VALUES (?,?,?,?,?,?)",
        [
            ("f1", "dogfood", "pkg.a", "Function", "a", "pkg/a.py"),
            ("f2", "dogfood", "pkg.b", "Function", "b", "pkg/a.py"),
            ("f3", "dogfood", "pkg.c", "Function", "c", "pkg/b.py"),
            ("f4", "dogfood", "pkg.d", "Function", "d", "pkg/c.py"),
        ],
    )
    con.execute(
        "INSERT INTO edges (src_fid, dst_fid, type, evidence)"
        " VALUES ('f1','f2','CALLS','structural')"
    )
    con.executemany(
        "INSERT INTO findings (pathology, kind, source, file_path, payload_json)"
        " VALUES (?,?,?,?,?)",
        [
            ("P1", "debug-leftover", "s2-astgrep", "pkg/a.py", "{}"),
            ("P2", "similar-to", "s2-jscpd", "pkg/a.py", "{}"),
            ("P2", "similar-to", "s2-jscpd", "pkg/a.py", "{}"),
            ("P2", "similar-to", "s2-jscpd", "pkg/b.py", "{}"),
            ("P5", "security-candidate", "s2-bandit", None, "{}"),
        ],
    )
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, payload_json, status)"
        " VALUES ('s-1','auth','auth slice','{}','active')"
    )
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, payload_json, status)"
        " VALUES ('s-0','old','old slice','{}','stale')"
    )
    con.execute("INSERT INTO structure (payload_json, status) VALUES ('{}','active')")
    con.executemany(
        "INSERT INTO transactions (tid, kind, status, payload_json) VALUES (?,?,?,?)",
        [
            ("tx-1", "T2", "committed", "{}"),
            ("tx-1", "T2", "needs_confirmation", "{}"),
            ("tx-2", "T4", "rolled_back", "{}"),
        ],
    )
    con.commit()


# --------------------------------------------------------------- run_brief 六 sections

def test_run_brief_sections(facts_db):
    _seed(facts_db)
    result = brief_mod.run_brief(facts_db, Path("repo"))
    assert result["repo"] == "dogfood"
    assert result["git_head"] == "abcdef1"
    assert result["etl_at"] == "2026-11-29T00:00:00Z"
    assert result["codebase"] == {"symbols": 4, "edges": 1, "files": 3}
    assert result["debt"]["by_pathology"] == {"P1": 1, "P2": 3, "P5": 1}
    assert result["debt"]["total"] == 5
    assert result["debt"]["per_1000_symbols"] == 1250  # round(5*1000/4)
    top = result["risk"]["top_files"]
    assert top[0] == {"file": "pkg/a.py", "findings": 3, "share_pct": 60.0}
    assert top[1]["file"] == "pkg/b.py" and top[1]["findings"] == 1
    gov = result["governance"]
    assert gov["slices_active"] == 1
    assert gov["structure_active"] == 1
    assert gov["transactions_total"] == 2  # DISTINCT tid
    assert gov["transactions_committed"] == 1
    assert gov["transactions_rolled_back"] == 1
    assert result["trend"]["available"] is False  # 首跑无趋势（下面单测锁）


def test_brief_first_run_no_trend(facts_db):
    _seed(facts_db)
    result = brief_mod.run_brief(facts_db, Path("repo"))
    trend = result["trend"]
    assert trend["available"] is False
    assert "first brief run" in trend["note"]
    rows = facts_db.execute(
        "SELECT caller_key, payload_json FROM runtime_evidence WHERE caller_key = ?",
        (brief_mod.HISTORY_KEY,),
    ).fetchall()
    assert len(rows) == 1  # 快照已 append（审计语义：append-only）
    snapshot = json.loads(rows[0][1])
    assert snapshot == {"total": 5, "by_pathology": {"P1": 1, "P2": 3, "P5": 1}}


def test_brief_second_run_arrows(facts_db):
    _seed(facts_db)
    brief_mod.run_brief(facts_db, Path("repo"))
    # 改数据：P2 +1（rising）、P5 -1（falling）→ 总量不变（total flat）
    facts_db.execute(
        "INSERT INTO findings (pathology, kind, source, file_path, payload_json)"
        " VALUES ('P2','similar-to','s2-jscpd','pkg/c.py','{}')"
    )
    facts_db.execute("DELETE FROM findings WHERE pathology = 'P5'")
    facts_db.commit()
    result = brief_mod.run_brief(facts_db, Path("repo"))
    trend = result["trend"]
    assert trend["available"] is True
    assert trend["delta_total"] == 0
    assert trend["direction"] == "flat"
    by = trend["by_pathology"]
    assert by["P2"] == {"delta": 1, "direction": "rising"}
    assert by["P5"] == {"delta": -1, "direction": "falling"}
    assert by["P1"] == {"delta": 0, "direction": "flat"}
    n = facts_db.execute(
        "SELECT COUNT(*) FROM runtime_evidence WHERE caller_key = ?",
        (brief_mod.HISTORY_KEY,),
    ).fetchone()[0]
    assert n == 2  # append-only：两快照并存


def test_brief_empty_db_no_zero_division(facts_db):
    """空 facts（schema-only）：零除守卫——density 0、无异常。"""
    result = brief_mod.run_brief(facts_db, Path("empty-repo"))
    assert result["repo"] == "empty-repo"  # meta 无 cbm_project → repo.name 兜底
    assert result["codebase"] == {"symbols": 0, "edges": 0, "files": 0}
    assert result["debt"]["total"] == 0
    assert result["debt"]["per_1000_symbols"] == 0
    assert result["risk"]["top_files"] == []
    assert result["governance"]["transactions_total"] == 0
    assert result["trend"]["available"] is False


def test_brief_files_fallback_without_meta(facts_db):
    """meta 缺 count_file_state（非 etl 产库/夹具）→ symbols 去重文件数兜底。"""
    facts_db.executemany(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path)"
        " VALUES (?,?,?,?,?,?)",
        [
            ("f1", "p", "pkg.a", "Function", "a", "pkg/a.py"),
            ("f2", "p", "pkg.b", "Function", "b", "pkg/a.py"),
            ("f3", "p", "pkg.c", "Function", "c", "pkg/b.py"),
        ],
    )
    facts_db.commit()
    result = brief_mod.run_brief(facts_db, Path("repo"))
    assert result["codebase"]["files"] == 2


# --------------------------------------------------------------- _face_brief 布局

def _canned_trend_result() -> dict:
    return {
        "repo": "dogfood",
        "git_head": "abcdef1",
        "etl_at": "2026-11-29T00:00:00Z",
        "codebase": {"symbols": 4, "edges": 1, "files": 3},
        "debt": {"by_pathology": {"P2": 3, "P5": 1}, "total": 4,
                 "per_1000_symbols": 1000},
        "risk": {"top_files": [{"file": "pkg/a.py", "findings": 3, "share_pct": 75.0}]},
        "governance": {"slices_active": 1, "structure_active": 1,
                       "transactions_total": 2, "transactions_committed": 1,
                       "transactions_rolled_back": 1, "last_activity": None},
        "trend": {"available": True, "delta_total": 1, "direction": "rising",
                  "by_pathology": {"P2": {"delta": 2, "direction": "rising"},
                                   "P5": {"delta": -1, "direction": "falling"}}},
    }


def test_face_brief_layout_ascii_and_sections():
    text = cli._face_brief(_canned_trend_result())
    assert text.isascii()
    assert text.splitlines()[0] == "vrp brief - dogfood"
    assert "  data as of : abcdef1 (2026-11-29T00:00:00Z)" in text
    assert "  codebase   : 4 symbols, 1 edges, 3 files" in text
    assert "  tech debt  : 4 findings (~1000 per 1000 symbols)" in text
    assert "    P2 duplicated logic" in text and ": 3" in text
    assert "  risk concentration (top files)" in text
    assert "    pkg/a.py : 3 (75.0%)" in text
    assert "  governance" in text
    assert "curated slices active     : 1" in text
    assert "refactor transactions     : 2 audited (1 committed, 1 rolled back)" in text
    assert "  trend (vs the previous brief run)" in text
    assert "    total : rising (+1)" in text
    assert "    P2 duplicated logic : rising (+2)" in text
    assert "    P5 security risk candidates : falling (-1)" in text
    assert "candidates, not confirmed defects" in text  # 措辞纪律


def test_face_brief_no_change_and_no_density():
    result = _canned_trend_result()
    result["debt"]["per_1000_symbols"] = None  # symbols=0 且有 findings → n/a
    result["trend"] = {"available": True, "delta_total": 0, "direction": "flat",
                       "by_pathology": {"P2": {"delta": 0, "direction": "flat"}}}
    text = cli._face_brief(result)
    assert "  tech debt  : 4 findings" in text
    assert "~" not in text.split("tech debt")[1].splitlines()[0]
    assert "    total : flat (0)" in text
    assert "    no change since the last brief run" in text


# --------------------------------------------------------------- CLI 接线

def test_cli_brief_end_to_end(tmp_path, capsys):
    """真 facts.db 文件端到端：face 首跑无趋势 → --json 二跑 flat。"""
    repo = tmp_path / "repo"
    (repo / ".vrp").mkdir(parents=True)
    facts = repo / ".vrp" / "facts.db"
    con = sqlite3.connect(facts)
    try:
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
        _seed(con)
    finally:
        con.close()
    assert cli.main(["brief", str(repo)]) == 0
    face = capsys.readouterr().out
    assert face.startswith("vrp brief - dogfood")
    assert "  tech debt  : 5 findings (~1250 per 1000 symbols)" in face
    assert "trend      : first brief run - trend arrows appear after the next run" in face
    assert cli.main(["brief", str(repo), "--json"]) == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert out == cli._dumps(payload) + "\n"  # 机读面字节钉（_dumps 同源）
    assert payload["repo"] == "dogfood"
    assert payload["trend"]["available"] is True  # 数据未变 → flat
    assert payload["trend"]["delta_total"] == 0


def test_cli_brief_missing_facts_db(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    with pytest.raises(SystemExit, match="facts.db missing - run 'vrp run' first"):
        cli.main(["brief", str(repo)])

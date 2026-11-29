"""G18（#256）：跨仓联邦查询（vrp xrepo）。

覆盖面：
- run_xrepo 多仓概览（per-repo git_head/etl_at/symbols/edges/findings 计数）；
- 跨仓名字交集 shared_names（2+ 仓定义同名=边界候选；排序 (-份数, name)；
  qualified 每仓映射；确定性——set 迭代序不定但出口排序钉死）；
- 路径去重（同仓重复入参 duplicates 记账不重复装载）；
- 仓名冲突消歧（同名目录 -2 后缀，输入序）；
- load_manifest 七形态（好形态+六坏形态 SystemExit；显式输入面单一形态）；
- manifest 边界候选（ok 边 boundary_candidates+shared_names 排序+note；
  未知仓名 unknown-repo+unknown_refs 不崩）；
- CLI 接线（face/rc=0/--json 字节钉 _dumps 同源/<2 仓 SystemExit/--manifest）。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vrp import cli
from vrp import xrepo as xrepo_mod

SCHEMA = Path(__file__).resolve().parent.parent / "vrp" / "schema" / "facts_schema.sql"


def _make_repo(root: Path, name: str, symbols: list[tuple[str, str]],
               edges: int = 0, findings: int = 0,
               git_head: str = "abcdef1234567890") -> Path:
    """夹具仓：真 facts.db 文件（schema 全量 executescript）+罐头数据。"""
    repo = root / name
    (repo / ".vrp").mkdir(parents=True)
    facts = repo / ".vrp" / "facts.db"
    con = sqlite3.connect(facts)
    try:
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
        con.execute(
            "INSERT INTO meta (key, value) VALUES ('git_head', ?)", (git_head,)
        )
        con.execute(
            "INSERT INTO meta (key, value) VALUES ('etl_at', ?)",
            ("2026-11-29T00:00:00Z",),
        )
        for i, (sym, qn) in enumerate(symbols):
            con.execute(
                "INSERT INTO symbols (fid, project, qualified_name, label,"
                " name, file_path) VALUES (?,?,?,?,?,?)",
                (f"{name}-{i}", name, qn, "Function", sym, f"pkg/{i}.py"),
            )
        for i in range(edges):
            con.execute(
                "INSERT INTO edges (src_fid, dst_fid, type, evidence)"
                " VALUES (?,?,?,?)",
                (f"{name}-{i}", f"{name}-{i + 1}", "CALLS", "structural"),
            )
        for i in range(findings):
            con.execute(
                "INSERT INTO findings (pathology, kind, source, file_path,"
                " payload_json) VALUES (?,?,?,?,?)",
                ("P2", "similar-to", "s2-jscpd", f"pkg/{i}.py", "{}"),
            )
        con.commit()
    finally:
        con.close()
    return repo


# --------------------------------------------------------------- run_xrepo 概览与交集

def test_run_xrepo_overview(tmp_path):
    a = _make_repo(tmp_path, "service-a",
                   [("parse_config", "pkg.cfg.parse_config"),
                    ("alpha", "pkg.a.alpha")],
                   edges=2, findings=3, git_head="aaaaaa1234567890")
    b = _make_repo(tmp_path, "service-b",
                   [("parse_config", "util.parse_config")],
                   edges=1, findings=1, git_head="bbbbbb1234567890")
    result = xrepo_mod.run_xrepo([a, b])
    assert [r["repo"] for r in result["repos"]] == ["service-a", "service-b"]
    ra, rb = result["repos"]
    assert ra["git_head"] == "aaaaaa1234567890"
    assert ra["etl_at"] == "2026-11-29T00:00:00Z"
    assert (ra["symbols"], ra["edges"], ra["findings"]) == (2, 2, 3)
    assert (rb["symbols"], rb["edges"], rb["findings"]) == (1, 1, 1)
    assert result["manifest"] is None
    assert result["duplicates"] == []


def test_run_xrepo_shared_names(tmp_path):
    a = _make_repo(tmp_path, "service-a",
                   [("parse_config", "pkg.cfg.parse_config")])
    b = _make_repo(tmp_path, "service-b",
                   [("parse_config", "util.parse_config"),
                    ("b_only", "pkg.b.b_only")])
    result = xrepo_mod.run_xrepo([a, b])
    shared = result["shared_names"]
    assert len(shared) == 1
    entry = shared[0]
    assert entry["name"] == "parse_config"
    assert entry["repos"] == ["service-a", "service-b"]
    assert entry["qualified"] == {
        "service-a": ["pkg.cfg.parse_config"],
        "service-b": ["util.parse_config"],
    }


def test_run_xrepo_shared_sort_and_three_repos(tmp_path):
    """排序 (-份数, name)：3 仓名先于 2 仓名；确定性（两跑 json 全等）。"""
    mk = lambda name: _make_repo(tmp_path, name, [("parse_config", f"{name}.pc")])
    a, b, c = mk("service-a"), mk("service-b"), mk("service-c")
    _make_repo(tmp_path, "service-a2", [])  # 不参与
    # a/b 再共享 helper
    con = sqlite3.connect(a / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name,"
        " file_path) VALUES ('x1','service-a','service-a.helper','Function',"
        "'helper','pkg/h.py')"
    )
    con.commit()
    con.close()
    con = sqlite3.connect(b / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name,"
        " file_path) VALUES ('x1','service-b','service-b.helper','Function',"
        "'helper','pkg/h.py')"
    )
    con.commit()
    con.close()
    result = xrepo_mod.run_xrepo([a, b, c])
    names = [s["name"] for s in result["shared_names"]]
    assert names == ["parse_config", "helper"]  # 3 仓名先于 2 仓名
    again = xrepo_mod.run_xrepo([a, b, c])
    assert json.dumps(result) == json.dumps(again)  # 确定性


def test_run_xrepo_no_shared(tmp_path):
    a = _make_repo(tmp_path, "service-a", [("a_only", "pkg.a")])
    b = _make_repo(tmp_path, "service-b", [("b_only", "pkg.b")])
    result = xrepo_mod.run_xrepo([a, b])
    assert result["shared_names"] == []


def test_run_xrepo_dedupe(tmp_path):
    a = _make_repo(tmp_path, "service-a", [("s", "pkg.s")])
    result = xrepo_mod.run_xrepo([a, a])
    assert len(result["repos"]) == 1
    assert result["duplicates"] == [str(a.resolve())]
    assert result["shared_names"] == []  # 去重后单仓不炸


def test_run_xrepo_display_collision(tmp_path):
    a = _make_repo(tmp_path / "x", "app", [("s", "pkg.s")])
    b = _make_repo(tmp_path / "y", "app", [("s", "pkg.s")])
    result = xrepo_mod.run_xrepo([a, b])
    assert [r["repo"] for r in result["repos"]] == ["app", "app-2"]
    assert result["shared_names"][0]["repos"] == ["app", "app-2"]


def test_run_xrepo_missing_facts_db(tmp_path):
    a = _make_repo(tmp_path, "service-a", [("s", "pkg.s")])
    empty = tmp_path / "service-b"
    empty.mkdir()
    with pytest.raises(SystemExit, match="facts.db missing - run 'vrp run' first"):
        xrepo_mod.run_xrepo([a, empty])


# --------------------------------------------------------------- load_manifest

def _write_manifest(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "services.json"
    p.write_text(text, encoding="utf-8")
    return p


def test_load_manifest_ok(tmp_path):
    p = _write_manifest(
        tmp_path,
        '{"edges": [{"from": "service-a", "to": "service-b",'
        ' "note": "REST /api/v1"}]}',
    )
    edges = xrepo_mod.load_manifest(p)
    assert edges == [{"from": "service-a", "to": "service-b",
                      "note": "REST /api/v1"}]


@pytest.mark.parametrize("text,match", [
    ("not json", "manifest is not valid JSON"),
    ('["edge"]', "manifest must be a JSON object"),
    ('{"edges": 1}', "manifest 'edges' must be a list"),
    ('{"edges": ["x"]}', "manifest edge must be an object"),
    ('{"edges": [{"from": "a"}]}', "manifest edge needs non-empty 'from'/'to' strings"),
    ('{"edges": [{"from": "a", "to": ""}]}', "manifest edge needs non-empty 'from'/'to' strings"),
    ('{"edges": [{"from": "a", "to": "b", "note": 3}]}', "manifest edge 'note' must be a string"),
])
def test_load_manifest_bad_shapes(tmp_path, text, match):
    p = _write_manifest(tmp_path, text)
    with pytest.raises(SystemExit, match=match):
        xrepo_mod.load_manifest(p)


def test_load_manifest_not_found(tmp_path):
    with pytest.raises(SystemExit, match="manifest not found"):
        xrepo_mod.load_manifest(tmp_path / "nope.json")


# --------------------------------------------------------------- manifest 联邦面

def test_run_xrepo_manifest_edges(tmp_path):
    a = _make_repo(tmp_path, "service-a",
                   [("parse_config", "pkg.cfg.parse_config"),
                    ("helper", "pkg.a.helper")])
    b = _make_repo(tmp_path, "service-b",
                   [("parse_config", "util.parse_config"),
                    ("helper", "pkg.b.helper"),
                    ("b_only", "pkg.b.b_only")])
    m = _write_manifest(
        tmp_path,
        '{"edges": [{"from": "service-a", "to": "service-b",'
        ' "note": "REST /api/v1"}]}',
    )
    result = xrepo_mod.run_xrepo([a, b], manifest=m)
    man = result["manifest"]
    assert man["path"] == str(m)
    assert man["unknown_refs"] == []
    assert len(man["edges"]) == 1
    edge = man["edges"][0]
    assert edge["status"] == "ok"
    assert edge["note"] == "REST /api/v1"
    assert edge["boundary_candidates"] == 2
    assert edge["shared_names"] == ["helper", "parse_config"]  # 排序钉死


def test_run_xrepo_manifest_unknown_refs(tmp_path):
    a = _make_repo(tmp_path, "service-a", [("s", "pkg.s")])
    b = _make_repo(tmp_path, "service-b", [("s", "pkg.s")])
    m = _write_manifest(
        tmp_path,
        '{"edges": [{"from": "ghost", "to": "service-b"},'
        ' {"from": "service-a", "to": "service-b"}]}',
    )
    result = xrepo_mod.run_xrepo([a, b], manifest=m)
    man = result["manifest"]
    assert man["unknown_refs"] == ["ghost"]
    assert man["edges"][0]["status"] == "unknown-repo"
    assert man["edges"][1]["status"] == "ok"  # 好边不受坏边影响


# --------------------------------------------------------------- 人读面

def test_render_text_ascii_and_layout(tmp_path):
    a = _make_repo(tmp_path, "service-a",
                   [("parse_config", "pkg.cfg.parse_config")],
                   edges=2, findings=3, git_head="aaaaaa1234567890")
    b = _make_repo(tmp_path, "service-b",
                   [("parse_config", "util.parse_config")],
                   findings=1, git_head="bbbbbb1234567890")
    m = _write_manifest(
        tmp_path,
        '{"edges": [{"from": "service-a", "to": "service-b",'
        ' "note": "REST /api/v1"}]}',
    )
    result = xrepo_mod.run_xrepo([a, b], manifest=m)
    text = xrepo_mod.render_text(result)
    assert text.isascii()
    assert text.splitlines()[0] == "vrp xrepo - 2 repos federated (read-only)"
    assert "  repo        : service-a (aaaaaa1, etl 2026-11-29T00:00:00Z)" in text
    assert "                symbols 1, edges 2, findings 3" in text
    assert "  shared names (defined in 2+ repos) : 1" in text
    assert "    parse_config (service-a, service-b)" in text
    assert "  manifest    : " + str(m) in text
    assert "    service-a -> service-b (REST /api/v1) : 1 boundary candidates" in text
    assert "      shared names (top 10): parse_config" in text
    assert "boundary candidates, not confirmed references" in text


def test_render_text_no_manifest_hint(tmp_path):
    a = _make_repo(tmp_path, "service-a", [("s", "pkg.s")])
    b = _make_repo(tmp_path, "service-b", [("s", "pkg.s")])
    result = xrepo_mod.run_xrepo([a, a, b])
    text = xrepo_mod.render_text(result)
    assert "  manifest    : not provided - overview and shared names only" in text
    assert "use --manifest <services.json> to declare cross-repo edges" in text
    assert "  duplicates  : " in text and "(deduplicated)" in text
    assert "  shared names (defined in 2+ repos) : 1" in text


def test_render_text_shared_cap(tmp_path):
    """face 面 shared names 截断（FACE_SHARED_LIMIT=20）+ --json 全量提示。"""
    syms = [(f"sym_{i:02d}", f"pkg.s{i}") for i in range(25)]
    a = _make_repo(tmp_path, "service-a", syms)
    b = _make_repo(tmp_path, "service-b", syms)
    result = xrepo_mod.run_xrepo([a, b])
    text = xrepo_mod.render_text(result)
    assert "  shared names (defined in 2+ repos) : 25" in text
    assert "    sym_00 (service-a, service-b)" in text
    assert "sym_24" not in text  # 截断在 20
    assert "    ... 5 more (use --json for the full list)" in text
    assert len(result["shared_names"]) == 25  # 机读面全量


# --------------------------------------------------------------- CLI 接线

def test_cli_xrepo_end_to_end(tmp_path, capsys):
    a = _make_repo(tmp_path, "service-a",
                   [("parse_config", "pkg.cfg.parse_config")])
    b = _make_repo(tmp_path, "service-b",
                   [("parse_config", "util.parse_config")])
    assert cli.main(["xrepo", str(a), str(b)]) == 0
    face = capsys.readouterr().out
    assert face.startswith("vrp xrepo - 2 repos federated (read-only)")
    assert "    parse_config (service-a, service-b)" in face
    assert "manifest    : not provided" in face


def test_cli_xrepo_manifest(tmp_path, capsys):
    a = _make_repo(tmp_path, "service-a", [("shared_thing", "pkg.a")])
    b = _make_repo(tmp_path, "service-b", [("shared_thing", "pkg.b")])
    m = _write_manifest(
        tmp_path,
        '{"edges": [{"from": "service-a", "to": "service-b"}]}',
    )
    assert cli.main(["xrepo", str(a), str(b), "--manifest", str(m)]) == 0
    face = capsys.readouterr().out
    assert "    service-a -> service-b : 1 boundary candidates" in face


def test_cli_xrepo_json_byte_pin(tmp_path, capsys):
    a = _make_repo(tmp_path, "service-a", [("s", "pkg.a")])
    b = _make_repo(tmp_path, "service-b", [("s", "pkg.b")])
    assert cli.main(["xrepo", str(a), str(b), "--json"]) == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert out == cli._dumps(payload) + "\n"  # 机读面字节钉（_dumps 同源）
    assert len(payload["repos"]) == 2
    assert payload["shared_names"][0]["name"] == "s"


def test_cli_xrepo_needs_two_repos(tmp_path):
    a = _make_repo(tmp_path, "service-a", [("s", "pkg.s")])
    with pytest.raises(SystemExit, match="xrepo needs at least 2 repos"):
        cli.main(["xrepo", str(a)])


def test_cli_xrepo_manifest_not_found(tmp_path):
    a = _make_repo(tmp_path, "service-a", [("s", "pkg.s")])
    b = _make_repo(tmp_path, "service-b", [("s", "pkg.s")])
    with pytest.raises(SystemExit, match="manifest not found"):
        cli.main(["xrepo", str(a), str(b),
                  "--manifest", str(tmp_path / "nope.json")])

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from vrp import nav

SCHEMA = Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql"


def _mk_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".vrp").mkdir(parents=True)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.commit()
    return repo


def _add_symbol(repo: Path, fid: str, qn: str, name: str, file_path: str, line: int, label: str = "Function") -> str:
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES (?, 'p', ?, ?, ?, ?, ?, ?, 'h')",
        (fid, qn, label, name, file_path, line, line + 2),
    )
    con.commit()
    con.close()
    return fid


def _add_edge(repo: Path, src: str, dst: str, etype: str = "CALLS") -> None:
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES (?, ?, ?, 'structural')",
        (src, dst, etype),
    )
    con.commit()
    con.close()


def _add_finding(repo: Path, pathology: str, fid: str | None, file_path: str | None, line: int | None = None) -> None:
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO findings (pathology, kind, source, anchor_fid, file_path, start_line, payload_json)"
        " VALUES (?, 'k', 's2-astgrep', ?, ?, ?, '{}')",
        (pathology, fid, file_path, line),
    )
    con.commit()
    con.close()


def test_nav_search_exact_first_and_fid_handle(tmp_path):
    repo = _mk_repo(tmp_path)
    f1 = _add_symbol(repo, "f1", "pkg.calc.total", "total", "pkg/calc.py", 1)
    _add_symbol(repo, "f2", "pkg.calc.total_all", "total_all", "pkg/calc.py", 5)
    _add_symbol(repo, "f3", "pkg.helpers.totalize", "totalize", "pkg/helpers.py", 1)
    _add_symbol(repo, "f4", "builtins.fake", "fake", "<python-builtins>", 1)
    out = nav.nav_search(repo, "total")
    assert out["count"] == 3
    assert out["results"][0]["fid"] == f1
    assert out["results"][0]["qualified_name"] == "pkg.calc.total"
    names = [r["name"] for r in out["results"]]
    assert names == ["total", "total_all", "totalize"]


def test_nav_search_empty_query_rejected_and_limit(tmp_path):
    repo = _mk_repo(tmp_path)
    for i in range(5):
        _add_symbol(repo, f"f{i}", f"pkg.m{i}", f"m{i}", "pkg/a.py", i)
    try:
        nav.nav_search(repo, "  ")
        raise AssertionError("empty query must raise")
    except SystemExit:
        pass
    out = nav.nav_search(repo, "m", limit=3)
    assert out["count"] == 3


def test_nav_architecture_dir_fallback(tmp_path):
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    _add_symbol(repo, "f2", "pkg.a.y", "y", "pkg/a.py", 9)
    _add_symbol(repo, "f3", "pkg.b.z", "z", "pkg/b.py", 1)
    _add_symbol(repo, "f4", "top.w", "w", "top.py", 1)
    _add_symbol(repo, "f5", "synth.s", "s", "<python-builtins>", 1)
    _add_finding(repo, "P1", "f1", "pkg/a.py", 3)
    out = nav.nav_architecture(repo)
    assert out["fallback"] == "dir-aggregation"
    assert out["total_symbols"] == 4
    assert out["total_findings"] == 1
    mods = {m["path"]: m for m in out["modules"]}
    assert mods["pkg"]["symbols"] == 3
    assert mods["pkg"]["files"] == 2
    assert mods["pkg"]["findings"] == 1
    assert mods["."]["files"] == 1
    assert set(mods) == {".", "pkg"}


def test_nav_module_symbols_findings_edges(tmp_path):
    repo = _mk_repo(tmp_path)
    f1 = _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    _add_symbol(repo, "f2", "pkg.a.y", "y", "pkg/a.py", 9)
    _add_symbol(repo, "f3", "pkg.b.z", "z", "pkg/b.py", 1)
    _add_edge(repo, "f1", "f2")
    _add_edge(repo, "f3", "f1")
    _add_finding(repo, "P3", f1, "pkg/a.py", 2)
    out = nav.nav_module(repo, "pkg/a.py")
    assert out["module_id"] == "pkg/a.py"
    assert [s["fid"] for s in out["symbols"]] == ["f1", "f2"]
    assert out["findings_by_pathology"] == {"P3": 1}
    assert out["edges_out"] == 1
    assert out["edges_in"] == 2  # f3->f1 与 f1->f2 的 dst 均在本文件
    try:
        nav.nav_module(repo, "nope.py")
        raise AssertionError("unknown module must raise")
    except SystemExit:
        pass


def test_nav_symbol_full_chain(tmp_path):
    repo = _mk_repo(tmp_path)
    f1 = _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    f2 = _add_symbol(repo, "f2", "pkg.b.z", "z", "pkg/b.py", 1)
    _add_edge(repo, "f1", "f2")
    _add_finding(repo, "P1", f2, "pkg/b.py", 3)
    out = nav.nav_symbol(repo, f2)
    assert out["level"] == "L2"
    assert out["symbol"]["qualified_name"] == "pkg.b.z"
    assert out["callers"][0]["fid"] == f1
    assert out["callers"][0]["type"] == "CALLS"
    assert out["callees"] == []
    assert out["findings"][0]["pathology"] == "P1"
    assert out["slices"] == []  # 无入库业务线（curate 前默认空）
    drill = nav.nav_symbol(repo, out["callers"][0]["fid"])
    assert drill["symbol"]["qualified_name"] == "pkg.a.x"
    try:
        nav.nav_symbol(repo, "missing")
        raise AssertionError("unknown fid must raise")
    except SystemExit:
        pass


def test_nav_callers_callees_paging(tmp_path):
    repo = _mk_repo(tmp_path)
    target = _add_symbol(repo, "t", "pkg.t.go", "go", "pkg/t.py", 1)
    for i in range(5):
        _add_symbol(repo, f"c{i}", f"pkg.c.f{i}", f"f{i}", "pkg/c.py", i + 1)
        _add_edge(repo, f"c{i}", "t", "CALLS")
    one = nav.nav_callers(repo, target, limit=3)
    assert one["count"] == 3
    assert one["truncated"] is True
    assert [n["fid"] for n in one["neighbors"]] == ["c0", "c1", "c2"]
    full = nav.nav_callers(repo, target, limit=50)
    assert full["truncated"] is False
    assert full["count"] == 5
    assert full["neighbors"][0]["qualified_name"] == "pkg.c.f0"
    assert full["neighbors"][0]["type"] == "CALLS"
    # callees：t 无出边
    none = nav.nav_callees(repo, target)
    assert none["neighbors"] == []
    assert none["truncated"] is False
    try:
        nav.nav_callers(repo, " ")
        raise AssertionError("empty fid must raise")
    except SystemExit:
        pass


def test_nav_callers_offset_paging(tmp_path):
    """#378 offset 真分页：limit-only 无法越过前 N，offset 翻页可（上游 codegraph #3449 同款）。"""
    repo = _mk_repo(tmp_path)
    target = _add_symbol(repo, "t", "pkg.t.go", "go", "pkg/t.py", 1)
    for i in range(5):
        _add_symbol(repo, f"c{i}", f"pkg.c.f{i}", f"f{i}", "pkg/c.py", i + 1)
        _add_edge(repo, f"c{i}", "t", "CALLS")
    page1 = nav.nav_callers(repo, target, limit=2, offset=0)
    assert page1["offset"] == 0
    assert [n["fid"] for n in page1["neighbors"]] == ["c0", "c1"]
    assert page1["total"] == 5
    assert page1["truncated"] is True
    page2 = nav.nav_callers(repo, target, limit=2, offset=2)
    assert page2["offset"] == 2
    assert [n["fid"] for n in page2["neighbors"]] == ["c2", "c3"]
    last = nav.nav_callers(repo, target, limit=2, offset=4)
    assert [n["fid"] for n in last["neighbors"]] == ["c4"]
    assert last["truncated"] is False
    beyond = nav.nav_callers(repo, target, limit=2, offset=50)
    assert beyond["neighbors"] == []
    assert beyond["truncated"] is False
    # callees 同参数面
    none = nav.nav_callees(repo, target, limit=2, offset=2)
    assert none["neighbors"] == []
    assert none["total"] == 0


def test_nav_callers_test_files_sort_last(tmp_path):
    """#378 非测试方优先（上游 codegraph #3432 同律）：limit 截断永不因测试调用方挤掉生产调用方。"""
    repo = _mk_repo(tmp_path)
    target = _add_symbol(repo, "t", "pkg.t.go", "go", "pkg/t.py", 1)
    # 测试调用方 qname 排序更靠前（a.test_fn < z.prod_fn）——纯 qname 序会挤掉生产方
    _add_symbol(repo, "tf", "a.test_fn", "test_fn", "tests/test_a.py", 1)
    _add_edge(repo, "tf", "t", "CALLS")
    _add_symbol(repo, "pf", "z.prod_fn", "prod_fn", "pkg/c.py", 1)
    _add_edge(repo, "pf", "t", "CALLS")
    one = nav.nav_callers(repo, target, limit=1)
    assert one["neighbors"][0]["fid"] == "pf"
    assert one["truncated"] is True
    full = nav.nav_callers(repo, target, limit=50)
    assert [n["fid"] for n in full["neighbors"]] == ["pf", "tf"]


def test_nav_symbol_preview_sorts_test_last(tmp_path):
    """#378 nav_symbol 内联 cap-20 预览同律：非测试方优先 + file_path 披露。"""
    repo = _mk_repo(tmp_path)
    target = _add_symbol(repo, "t", "pkg.t.go", "go", "pkg/t.py", 1)
    _add_symbol(repo, "tf", "a.test_fn", "test_fn", "tests/test_a.py", 1)
    _add_edge(repo, "tf", "t", "CALLS")
    _add_symbol(repo, "pf", "z.prod_fn", "prod_fn", "pkg/c.py", 1)
    _add_edge(repo, "pf", "t", "CALLS")
    out = nav.nav_symbol(repo, target)
    assert [c["fid"] for c in out["callers"]] == ["pf", "tf"]
    assert out["callers"][0]["file_path"] == "pkg/c.py"
    assert out["callers"][1]["file_path"] == "tests/test_a.py"


def test_nav_slice_lookup(tmp_path):
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    _add_symbol(repo, "f2", "pkg.b.z", "z", "pkg/b.py", 1)
    _add_edge(repo, "f1", "f2")
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, payload_json, status) VALUES (?, ?, ?, ?, 'active')",
        ("flow-1", "业务线", "摘要", json.dumps({
            "steps": [{"fid": "f1", "role": "entry"}, {"fid": "f2", "role": "persist"}],
            "acts": [{"name": "全程", "from_step": 0, "to_step": 1}],
        })),
    )
    con.commit()
    con.close()
    out = nav.nav_slice(repo, "flow-1")
    assert out["level"] == "slice"
    assert out["status"] == "active"
    assert [s["fid"] for s in out["steps"]] == ["f1", "f2"]
    assert out["steps"][0]["role"] == "entry"
    assert out["steps"][1]["qualified_name"] == "pkg.b.z"
    assert out["acts"] == [{"name": "全程", "from_step": 0, "to_step": 1}]
    try:
        nav.nav_slice(repo, "ghost")
        raise AssertionError("unknown slice must raise")
    except SystemExit:
        pass


def test_nav_architecture_structure_branch(tmp_path):
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    _add_symbol(repo, "f2", "pkg.b.z", "z", "pkg/b.py", 1)
    _add_symbol(repo, "f3", "pkg.b.w", "w", "pkg/b.py", 5)
    _add_edge(repo, "f1", "f2")
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({
            "modules": [
                {"module_id": "m1", "name": "甲", "responsibility": "r1", "symbol_fids": ["f1"], "layer": "domain"},
                {"module_id": "m2", "name": "乙", "responsibility": "r2", "symbol_fids": ["f2", "f3"], "layer": "service"},
            ],
            "layers": [
                {"name": "domain", "may_depend_on": []},
                {"name": "service", "may_depend_on": ["domain"]},
            ],
        }),),
    )
    con.commit()
    con.close()
    out = nav.nav_architecture(repo)
    assert out["source"] == "structure"
    assert [m["module_id"] for m in out["modules"]] == ["m1", "m2"]
    assert out["modules"][0]["symbols"] == 1
    assert out["modules"][0]["sample_fids"] == ["f1"]
    assert out["module_edges"] == [{"from": "m1", "to": "m2", "count": 1}]
    assert out["unassigned_symbols"] == 0
    assert out["layers"][1]["may_depend_on"] == ["domain"]


def test_nav_path_shortest_route(tmp_path):
    repo = _mk_repo(tmp_path)
    for fid, qn in (("a", "pkg.a.ent"), ("b", "pkg.b.mid"), ("c", "pkg.c.shortcut"), ("d", "pkg.d.exit")):
        _add_symbol(repo, fid, qn, qn.split(".")[-1], f"pkg/{fid}.py", 1)
    _add_edge(repo, "a", "b")
    _add_edge(repo, "b", "c")
    _add_edge(repo, "c", "d")
    _add_edge(repo, "a", "c")  # 捷径：a→c→d 两跳
    out = nav.nav_path(repo, "a", "d")
    assert out["found"] is True
    assert out["hops"] == 2
    assert [p["fid"] for p in out["path"]] == ["a", "c", "d"]
    assert out["path"][0]["qualified_name"] == "pkg.a.ent"
    assert [h["type"] for h in out["hops_detail"]] == ["CALLS", "CALLS"]
    assert out["hops_detail"][0]["from_fid"] == "a"
    assert out["hops_detail"][0]["to_fid"] == "c"
    # 反向不可达（边方向 src→dst）
    rev = nav.nav_path(repo, "d", "a")
    assert rev["found"] is False
    assert rev["nodes_searched"] >= 1


def test_nav_path_depth_bound(tmp_path):
    repo = _mk_repo(tmp_path)
    for fid in ("a", "b", "c"):
        _add_symbol(repo, fid, f"pkg.{fid}", fid, f"pkg/{fid}.py", 1)
    _add_edge(repo, "a", "b")
    _add_edge(repo, "b", "c")
    shallow = nav.nav_path(repo, "a", "c", max_hops=1)
    assert shallow["found"] is False
    assert shallow["max_hops"] == 1
    deep = nav.nav_path(repo, "a", "c", max_hops=5)
    assert deep["found"] is True
    assert deep["hops"] == 2
    assert [p["fid"] for p in deep["path"]] == ["a", "b", "c"]


def test_nav_path_cycle_safe_no_repeat(tmp_path):
    repo = _mk_repo(tmp_path)
    for fid in ("a", "b", "c", "d"):
        _add_symbol(repo, fid, f"pkg.{fid}", fid, f"pkg/{fid}.py", 1)
    _add_edge(repo, "a", "b")
    _add_edge(repo, "b", "c")
    _add_edge(repo, "c", "a")  # 环
    _add_edge(repo, "c", "d")
    out = nav.nav_path(repo, "a", "d")
    assert out["found"] is True
    assert out["hops"] == 3
    fids = [p["fid"] for p in out["path"]]
    assert fids == ["a", "b", "c", "d"]
    assert len(set(fids)) == len(fids)  # 无重复节点（BFS 去重）


def test_nav_path_parallel_edges_deterministic(tmp_path):
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "a", "pkg.a.x", "x", "pkg/a.py", 1)
    _add_symbol(repo, "b", "pkg.b.y", "y", "pkg/b.py", 1)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence, confidence) VALUES ('a', 'b', 'IMPORTS', 'structural', 0.5)")
    con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence, confidence) VALUES ('a', 'b', 'CALLS', 'structural', 0.9)")
    con.commit()
    con.close()
    out = nav.nav_path(repo, "a", "b")
    assert out["hops_detail"][0]["type"] == "CALLS"  # (type, evidence) 字典序确定性选一
    assert out["hops_detail"][0]["confidence"] == 0.9


def test_nav_path_validation(tmp_path):
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "a", "pkg.a.x", "x", "pkg/a.py", 1)
    for bad in ((" ", "a"), ("a", " "), ("a", "a"), ("a", "ghost"), ("ghost", "a")):
        try:
            nav.nav_path(repo, bad[0], bad[1])
            raise AssertionError(f"must reject: {bad!r}")
        except SystemExit:
            pass


def test_query_facts_select_only_guard(tmp_path):
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    ok = nav.query_facts(repo, "SELECT COUNT(*) AS n FROM symbols")
    assert ok["rows"] == [{"n": 1}]
    with_cte = nav.query_facts(
        repo, "WITH t AS (SELECT 1 AS v) SELECT v FROM t"
    )
    assert with_cte["rows"] == [{"v": 1}]
    for bad in (
        "INSERT INTO symbols VALUES ('x')",
        "DROP TABLE symbols",
        "UPDATE symbols SET name='x'",
        "PRAGMA journal_mode",
        "SELECT 1; DROP TABLE symbols",
        "",
    ):
        try:
            nav.query_facts(repo, bad)
            raise AssertionError(f"must reject: {bad!r}")
        except SystemExit:
            pass


def test_query_facts_params_and_truncation(tmp_path):
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    _add_symbol(repo, "f2", "pkg.a.y", "y", "pkg/a.py", 5)
    out = nav.query_facts(
        repo, "SELECT qualified_name FROM symbols WHERE name = ?", json.dumps(["x"])
    )
    assert out["rows"] == [{"qualified_name": "pkg.a.x"}]
    try:
        nav.query_facts(repo, "SELECT 1", params='{"not":"list"}')
        raise AssertionError("non-list params must raise")
    except SystemExit:
        pass
    trunc = nav.query_facts(repo, "SELECT fid FROM symbols", max_rows=1)
    assert trunc["truncated"] is True
    assert trunc["rowcount"] == 1
    full = nav.query_facts(repo, "SELECT fid FROM symbols", max_rows=10)
    assert full["truncated"] is False
    assert full["rowcount"] == 2


def test_nav_slice_corrupt_payload_clean_error(tmp_path):
    """R-G N1: 坏 payload_json 给干净 corrupt 错误（与 _slices_of 同列容错口径），非裸 JSONDecodeError。"""
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, status, payload_json)"
        " VALUES ('bad', 'n', 's', 'active', 'not-json{')"
    )
    con.commit()
    con.close()
    try:
        nav.nav_slice(repo, "bad")
        raise AssertionError("corrupt slice payload must raise SystemExit")
    except SystemExit as exc:
        assert "corrupt slice payload" in str(exc)


def test_nav_slice_nondict_payload_clean_error(tmp_path):
    """R-X：合法 JSON 非 dict payload 同 corrupt 语义给干净 SystemExit，非裸 AttributeError。

    旧代码 json.loads 成功后 payload.get("steps") 对 list 裸抛
    AttributeError（离因果远）；语义上与 'not-json{' 同为"坏 payload"。
    """
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, status, payload_json)"
        " VALUES ('nondict', 'n', 's', 'active', '[1, 2]')"
    )
    con.commit()
    con.close()
    try:
        nav.nav_slice(repo, "nondict")
        raise AssertionError("non-dict slice payload must raise SystemExit")
    except SystemExit as exc:
        assert "corrupt slice payload" in str(exc)


def test_slices_of_nondict_payload_skipped_good_still_found(tmp_path):
    """R-X：_slices_of 对合法 JSON 非 dict 跳过（同 JSONDecodeError 容错列），好 slice 不受累。"""
    repo = _mk_repo(tmp_path)
    fid = _add_symbol(repo, "f-nx", "pkg.a", "a", "pkg/x.py", 3)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.executemany(
        "INSERT INTO slices (slice_id, name, summary, status, payload_json) VALUES (?, 'n', 's', 'active', ?)",
        [("bad-nondict", json.dumps([fid])), ("good-flow", json.dumps({"steps": [{"fid": fid}]}))],
    )
    con.commit()
    con.close()
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    try:
        found = nav._slices_of(con, fid)
    finally:
        con.close()
    assert [s["slice_id"] for s in found] == ["good-flow"]
def test_nav_architecture_nondict_structure_fallback(tmp_path):
    """R-AD：active structure 载荷合法 JSON 非 dict → 目录聚合兜底（与不可解析同降级）。"""
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "fid-a", "pkg.a", "a", "pkg/a.py", 1)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("INSERT INTO structure (payload_json, status) VALUES ('[1, 2]', 'active')")
    con.commit()
    con.close()
    arch = nav.nav_architecture(repo)
    assert arch["fallback"] == "dir-aggregation"


def test_nav_architecture_nested_shape_violation_falls_back(tmp_path):
    """R-AG D1：modules 内非 dict 项 / symbol_fids 非列表（手改库/异源写入，违背
    curate 入库契约）→ 整体降级目录聚合，非裸 AttributeError 击穿 MCP _guard。"""
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "fid-a", "pkg.a", "a", "pkg/a.py", 1)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({
            "modules": [
                {"module_id": "m1", "name": "甲", "responsibility": "r", "symbol_fids": ["fid-a"], "layer": "L"},
                42,
            ],
            "layers": [{"name": "L", "may_depend_on": []}],
        }),),
    )
    con.commit()
    con.close()
    arch = nav.nav_architecture(repo)
    assert arch["fallback"] == "dir-aggregation"


def test_nav_architecture_structure_symbol_fids_nonlist_falls_back(tmp_path):
    """R-AG D1 变体：symbol_fids 为字符串（逐字符迭代污染 fid_to_mod）→ 整体降级。"""
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "fid-a", "pkg.a", "a", "pkg/a.py", 1)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({
            "modules": [
                {"module_id": "m1", "name": "甲", "responsibility": "r", "symbol_fids": "fid-a", "layer": "L"},
            ],
            "layers": [{"name": "L", "may_depend_on": []}],
        }),),
    )
    con.commit()
    con.close()
    arch = nav.nav_architecture(repo)
    assert arch["fallback"] == "dir-aggregation"


def test_nav_slice_nondict_step_skipped_good_steps_stay(tmp_path):
    """R-AG D2：steps 内非 dict 项（手改库/异源写入）跳过（与 _slices_of
    isinstance(step, dict) 同口径），好 step 不受累，非裸 AttributeError。"""
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    _add_symbol(repo, "f2", "pkg.b.z", "z", "pkg/b.py", 1)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, status, payload_json) VALUES (?, 'n', 's', 'active', ?)",
        ("flow-mixed", json.dumps({"steps": [{"fid": "f1"}, "not-a-dict", {"fid": "f2"}], "acts": []})),
    )
    con.commit()
    con.close()
    out = nav.nav_slice(repo, "flow-mixed")
    assert [s["fid"] for s in out["steps"]] == ["f1", "f2"]
    assert [s["step"] for s in out["steps"]] == [0, 2]
    assert out["steps"][0]["qualified_name"] == "pkg.a.x"


def test_nav_slice_steps_nonlist_treated_empty(tmp_path):
    """R-AG D2 变体：steps 非 list（字符串逐字符迭代面）→ 空迭代不炸。"""
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, status, payload_json) VALUES (?, 'n', 's', 'active', ?)",
        ("flow-strsteps", json.dumps({"steps": "f1", "acts": []})),
    )
    con.commit()
    con.close()
    out = nav.nav_slice(repo, "flow-strsteps")
    assert out["steps"] == []


def test_query_facts_time_budget_interrupts_pathological_query(tmp_path):
    """R-AH：合法但病态的 SELECT（白名单通过）不得挂死 query_facts——
    无界交叉积 count（200^5=3.2e11 次迭代，平坦内存）须被时间预算中断。
    子进程双向有界：修复前 >30s 超时杀（红），修复后 1s 预算诚实退出（绿）。"""
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    for i in range(200):
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
            " VALUES (?, 'p', ?, 'Function', ?, 'pkg/bulk.py', ?, ?, 'h')",
            (f"b{i}", f"m.f{i}", f"f{i}", i, i + 2),
        )
    con.commit()
    con.close()
    code = "import sys\nsys.path.insert(0, sys.argv[1])\nfrom pathlib import Path\nfrom vrp import nav\nnav.QUERY_TIME_BUDGET_S = 1.0\nnav.query_facts(Path(sys.argv[2]), sys.argv[3])"
    sql = "SELECT count(*) FROM symbols a, symbols b, symbols c, symbols d, symbols e"
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code, str(Path(__file__).resolve().parents[1]), str(repo), sql],
            capture_output=True, text=True, timeout=30,
        )
    except subprocess.TimeoutExpired:
        raise AssertionError("query_facts hung >30s on unbounded cross-join: no time budget guard")
    assert proc.returncode != 0
    assert "time budget" in proc.stderr


# ---------- 缝合线查询面（#143 A 件，学 unwind seams） ----------

def _add_structure(repo: Path, modules: list[dict]) -> None:
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({
            "modules": modules,
            "layers": [{"name": m.get("layer", "L"), "may_depend_on": []} for m in modules],
        }),),
    )
    con.commit()
    con.close()


def test_nav_seams_aggregates_cross_module_edges(tmp_path):
    """跨模块边按有序模块对聚合（总数/by_type/fid 对数），内部/未分配分流。"""
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    _add_symbol(repo, "f2", "pkg.b.y", "y", "pkg/b.py", 1)
    _add_symbol(repo, "f3", "pkg.c.z", "z", "pkg/c.py", 1)
    _add_symbol(repo, "f9", "pkg.d.orphan", "orphan", "pkg/d.py", 1)  # 未入 structure
    _add_structure(repo, [
        {"module_id": "m1", "name": "甲", "responsibility": "r", "symbol_fids": ["f1", "f2"], "layer": "L"},
        {"module_id": "m2", "name": "乙", "responsibility": "r", "symbol_fids": ["f3"], "layer": "L"},
    ])
    _add_edge(repo, "f1", "f3", "CALLS")            # m1→m2
    _add_edge(repo, "f1", "f3", "CALL_REFERENCE")   # m1→m2 第二类
    _add_edge(repo, "f3", "f1", "CALLS")            # m2→m1 反向
    _add_edge(repo, "f1", "f2", "CALLS")            # m1 内部
    _add_edge(repo, "f1", "f9", "CALLS")            # 未分配（f9 不在任何模块）
    out = nav.nav_seams(repo)
    assert out["structure"] == "active"
    assert [(m["module_id"], m["symbols"]) for m in out["modules"]] == [("m1", 2), ("m2", 1)]
    assert out["internal_edges"] == 1
    assert out["unassigned_edges"] == 1
    assert len(out["seams"]) == 2
    s12 = next(s for s in out["seams"] if (s["from"], s["to"]) == ("m1", "m2"))
    assert s12["edges"] == 2 and s12["by_type"] == {"CALL_REFERENCE": 1, "CALLS": 1}
    assert s12["fid_pairs"] == 1 and s12["capped"] is False
    assert s12["top_edges"][0]["edges"] == 2
    assert "x (pkg/a.py:1)" in s12["top_edges"][0]["src"]
    s21 = next(s for s in out["seams"] if (s["from"], s["to"]) == ("m2", "m1"))
    assert s21["edges"] == 1
    # 非缝边类型（DEFINES 等结构边）不入缝合线
    _add_edge(repo, "f2", "f3", "DEFINES")
    out2 = nav.nav_seams(repo)
    assert sum(s["edges"] for s in out2["seams"]) == 3


def test_nav_seams_missing_structure_honest(tmp_path):
    """无 structure 表/无 active 行 → structure=missing 诚实降级。"""
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    out = nav.nav_seams(repo)
    assert out["structure"] == "missing"
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("INSERT INTO structure (payload_json, status) VALUES ('{}', 'rejected')")
    con.commit()
    con.close()
    assert nav.nav_seams(repo)["structure"] == "missing"


def test_nav_seams_corrupt_payload_rejected(tmp_path):
    """坏 payload（不可解析/非 dict/空 modules/嵌套违形）→ SystemExit 不部分采信。"""
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    for bad in ("{not json", "[1, 2]", json.dumps({"modules": []}),
                json.dumps({"modules": [42]})):
        con.execute("DELETE FROM structure")
        con.execute("INSERT INTO structure (payload_json, status) VALUES (?, 'active')", (bad,))
        con.commit()
        try:
            nav.nav_seams(repo)
            raise AssertionError("corrupt structure must raise")
        except SystemExit:
            pass
    con.close()


def test_nav_seams_cap_and_determinism(tmp_path, monkeypatch):
    """top 边样本帽：超帽 capped=true（计数不受影响）；两调用结果全等。"""
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "fa", "pkg.a.a", "a", "pkg/a.py", 1)
    fids_b = []
    for i in range(5):
        fid = f"fb{i}"
        fids_b.append(fid)
        _add_symbol(repo, fid, f"pkg.b.m{i}", f"m{i}", "pkg/b.py", i)
    _add_structure(repo, [
        {"module_id": "m1", "name": "甲", "responsibility": "r", "symbol_fids": ["fa"], "layer": "L"},
        {"module_id": "m2", "name": "乙", "responsibility": "r", "symbol_fids": fids_b, "layer": "L"},
    ])
    for fid in fids_b:
        _add_edge(repo, "fa", fid)
    monkeypatch.setattr(nav, "SEAM_EDGES_CAP", 2)
    out = nav.nav_seams(repo)
    s = out["seams"][0]
    assert s["edges"] == 5 and s["fid_pairs"] == 5 and s["capped"] is True
    assert len(s["top_edges"]) == 2  # 帽截断样本，计数 5 不受影响
    assert nav.nav_seams(repo) == out  # 确定性


def test_nav_seams_cli_wiring(tmp_path, capsys):
    """CLI vrp seams 接线（读面走 build_parser 全链）。"""
    from vrp import cli
    repo = _mk_repo(tmp_path)
    _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    argv = cli.build_parser().parse_args(["seams", str(repo), "--json"])
    assert argv.func is cli.cmd_seams
    assert argv.func(argv) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["structure"] == "missing"


def test_nav_architecture_cross_chunk_edges_counted(tmp_path):
    """#301：_architecture_from_structure 原分块双 IN 只查同块内边——
    fid_to_mod 键数超 FID_CHUNK(500) 时跨块边静默漏计（#299 同族复写，
    探针坐实 800 fids 真值 20 只计 10）；修复走 edges 全表扫 + Python
    归属查表（nav_seams 同款形状），跨块边全数计到。"""
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    mods = []
    for prefix, mid, src in (("fa", "mod-a", "a.py"), ("fb", "mod-b", "b.py")):
        fids = [f"{prefix}{i:03d}" for i in range(400)]
        mods.append({"module_id": mid, "name": mid, "responsibility": "r",
                     "symbol_fids": fids, "layer": "L"})
        for fid in fids:
            con.execute(
                "INSERT INTO symbols (fid, project, qualified_name, label, name,"
                " file_path, start_line, end_line, content_hash)"
                " VALUES (?, 'p', ?, 'Function', ?, ?, 1, 2, 'h')",
                (fid, fid, fid, src))
    # 块1 = fa000-399 + fb000-099；块2 = fb100-399：块内 10 + 真跨块 10
    for i in list(range(10)) + list(range(100, 110)):
        con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence)"
                    " VALUES ('fa000', ?, 'CALLS', 'structural')", (f"fb{i:03d}",))
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({"modules": mods,
                     "layers": [{"name": "L", "may_depend_on": []}]}),),
    )
    con.commit()
    con.close()
    out = nav.nav_architecture(repo)
    assert out["module_edges"] == [{"from": "mod-a", "to": "mod-b", "count": 20}]


def test_nav_module_findings_by_pathology_full_count(tmp_path):
    """#301：findings_by_pathology 原基于 cap-20 截断子集计数（探针坐实：
    25 P1 + 3 P9 场景报 {'P1': 20}——P9 全丢、P1 少计）；修复改全量 SQL
    聚合不受呈现 cap 影响；findings 列表截断加 findings_truncated 信号。"""
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name,"
        " file_path, start_line, end_line, content_hash)"
        " VALUES ('f1', 'p', 'q', 'Function', 'n', 'x.py', 1, 2, 'h')")
    for i in range(25):
        con.execute("INSERT INTO findings (pathology, kind, source, file_path,"
                    " start_line, end_line, payload_json)"
                    " VALUES ('P1', 'k', 's', 'x.py', ?, ?, '{}')", (i + 1, i + 1))
    for i in range(3):
        con.execute("INSERT INTO findings (pathology, kind, source, file_path,"
                    " start_line, end_line, payload_json)"
                    " VALUES ('P9', 'k', 's', 'x.py', ?, ?, '{}')", (i + 100, i + 100))
    con.commit()
    con.close()
    out = nav.nav_module(repo, "x.py")
    assert out["findings_by_pathology"] == {"P1": 25, "P9": 3}
    assert len(out["findings"]) == 20
    assert out["findings_truncated"] is True


def test_nav_symbol_findings_truncated_signal(tmp_path):
    """#327：nav_symbol findings cap-20 截断诚实信号（修前 21 条场景静默
    截断无注记——探针坐实；nav_module findings_truncated 同口径）。"""
    repo = _mk_repo(tmp_path)
    f1 = _add_symbol(repo, "f1", "pkg.a.x", "x", "pkg/a.py", 1)
    g1 = _add_symbol(repo, "g1", "pkg.b.y", "y", "pkg/b.py", 1)
    for i in range(21):
        _add_finding(repo, "P1", f1, "pkg/a.py", i)
    _add_finding(repo, "P2", g1, "pkg/b.py", 3)
    out = nav.nav_symbol(repo, f1)
    assert len(out["findings"]) == 20, "cap-20 截断"
    assert out["findings_truncated"] is True, "超帽必须诚实标记"
    out2 = nav.nav_symbol(repo, g1)
    assert len(out2["findings"]) == 1
    assert out2["findings_truncated"] is False


def test_nav_architecture_modules_total_truncation(tmp_path):
    """#327：L0 modules cap-50 截断诚实注记（modules_total 全量真值；
    修前 51 目录静默截断无注记——探针坐实）。"""
    repo = _mk_repo(tmp_path)
    for i in range(51):
        _add_symbol(repo, f"m{i:02d}", f"pkg.m{i:02d}.x", "x", f"d{i:02d}/a.py", 1)
    out = nav.nav_architecture(repo)
    assert out["fallback"] == "dir-aggregation"
    assert len(out["modules"]) == 50, "cap-50 截断"
    assert out["modules_total"] == 51, "全量真值（len<total 即截断信号）"

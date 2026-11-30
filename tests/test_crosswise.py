"""#269 B6-4' 件 D 测试：四方对账 vrp crosswise（全夹具零真件）。

案卷摄取幂等/形状守卫 + 三读面（logs 四象限复用、calls 三分类重算、
cases 邻域 join recall 测量）+ 陈旧库缺表优雅零面 + CLI 接线。
"""

import json
import sqlite3
from pathlib import Path

import pytest

from vrp import cli, crosswise, logs, traces

SCHEMA = Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql"


def _mk_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".vrp").mkdir(parents=True)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute("INSERT INTO meta (key, value) VALUES ('git_head', '')")
    con.commit()
    con.close()
    return repo


def _con(repo: Path) -> sqlite3.Connection:
    return sqlite3.connect(repo / ".vrp" / "facts.db")


def _add_symbol(repo: Path, fid: str, qn: str) -> None:
    con = _con(repo)
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES (?, 'p', ?, 'Function', ?, 'src/x.py', 1, 3, 'h')",
        (fid, qn, qn),
    )
    con.commit()
    con.close()


def _add_edge(repo: Path, src: str, dst: str, etype: str = "CALLS") -> None:
    con = _con(repo)
    con.execute(
        "INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES (?, ?, ?, 'structural')",
        (src, dst, etype),
    )
    con.commit()
    con.close()


def _add_finding(
    repo: Path,
    kind: str,
    file_path: str,
    start_line: int,
    end_line: int,
    pathology: str = "P3",
    source: str = "s2-test",
) -> None:
    con = _con(repo)
    con.execute(
        "INSERT INTO findings (pathology, kind, source, file_path, start_line, end_line, payload_json)"
        " VALUES (?,?,?,?,?,?,?)",
        (pathology, kind, source, file_path, start_line, end_line, "{}"),
    )
    con.commit()
    con.close()


def _write(tmp_path: Path, name: str, payload) -> Path:
    p = tmp_path / name
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


def _case_rows(repo: Path) -> list[tuple]:
    con = _con(repo)
    try:
        return con.execute(
            "SELECT label, case_id, file, line, severity, summary FROM case_index"
            " ORDER BY label, case_id"
        ).fetchall()
    finally:
        con.close()


# ---------- 案卷摄取 ----------


def test_ingest_cases_stores_and_replaces_idempotent(tmp_path):
    """per label 整批替换：同 label 重导入旧行清空，他 label 不受累。"""
    repo = _mk_repo(tmp_path)
    f1 = _write(tmp_path, "c1.json", {
        "cases": [{"id": "A-1", "file": "src/x.py", "line": 10, "severity": "P1", "summary": "case one"}],
        "label": "audit-1",
    })
    f2 = _write(tmp_path, "c2.json", {
        "cases": [{"id": "B-1", "file": "src/y.py", "line": 20, "summary": "case two"}],
        "label": "audit-1",
    })
    f3 = _write(tmp_path, "c3.json", {
        "cases": [{"id": "C-1", "file": "src/z.py", "line": 30}],
        "label": "audit-2",
    })
    con = _con(repo)
    try:
        out1 = crosswise.ingest_cases(con, f1)
        crosswise.ingest_cases(con, f3)
        assert _case_rows(repo) == [
            ("audit-1", "A-1", "src/x.py", 10, "P1", "case one"),
            ("audit-2", "C-1", "src/z.py", 30, "", ""),
        ]
        out2 = crosswise.ingest_cases(con, f2)  # audit-1 重导入——整批替换
    finally:
        con.close()
    assert out1["ok"] and out1["cases"] == 1
    assert out2["label"] == "audit-1" and out2["cases"] == 1
    assert _case_rows(repo) == [
        ("audit-1", "B-1", "src/y.py", 20, "", "case two"),
        ("audit-2", "C-1", "src/z.py", 30, "", ""),
    ]


def test_ingest_cases_label_priority_and_default(tmp_path):
    """label 优先级：CLI 参数 > 文件 'label' 字段 > "unlabeled"（logs/traces 同默认）。"""
    repo = _mk_repo(tmp_path)
    f = _write(tmp_path, "c.json", {"cases": [{"id": "A", "file": "a.py", "line": 1}]})
    con = _con(repo)
    try:
        assert crosswise.ingest_cases(con, f)["label"] == "unlabeled"
        assert crosswise.ingest_cases(con, f, label="cli-wins")["label"] == "cli-wins"
    finally:
        con.close()
    assert _case_rows(repo) == [
        ("cli-wins", "A", "a.py", 1, "", ""),
        ("unlabeled", "A", "a.py", 1, "", ""),
    ]


def test_ingest_cases_invalid_shapes_rejected(tmp_path):
    """形状违例整文件拒绝（诚实失败优于部分采信）；拒绝路径零写入。"""
    repo = _mk_repo(tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    con = _con(repo)
    try:
        with pytest.raises(SystemExit, match="not valid JSON"):
            crosswise.ingest_cases(con, bad)
        with pytest.raises(SystemExit, match="must be a JSON object"):
            crosswise.ingest_cases(con, _write(tmp_path, "arr.json", [1]))
        with pytest.raises(SystemExit, match="'cases' must be an array"):
            crosswise.ingest_cases(con, _write(tmp_path, "noc.json", {"label": "x"}))
        with pytest.raises(SystemExit, match="cases\\[0\\] must be an object"):
            crosswise.ingest_cases(con, _write(tmp_path, "item.json", {"cases": ["nope"]}))
        with pytest.raises(SystemExit, match="'id' must be a non-empty string"):
            crosswise.ingest_cases(con, _write(tmp_path, "nid.json", {"cases": [{"id": "", "file": "a.py", "line": 1}]}))
        with pytest.raises(SystemExit, match="'file' must be a non-empty string"):
            crosswise.ingest_cases(con, _write(tmp_path, "nfile.json", {"cases": [{"id": "A", "file": "", "line": 1}]}))
        with pytest.raises(SystemExit, match="'line' must be an integer"):
            crosswise.ingest_cases(con, _write(tmp_path, "bline.json", {"cases": [{"id": "A", "file": "a.py", "line": True}]}))
        with pytest.raises(SystemExit, match="'line' must be an integer"):
            crosswise.ingest_cases(con, _write(tmp_path, "sline.json", {"cases": [{"id": "A", "file": "a.py", "line": "1"}]}))
        with pytest.raises(SystemExit, match="'severity' must be a string"):
            crosswise.ingest_cases(con, _write(tmp_path, "sev.json", {"cases": [{"id": "A", "file": "a.py", "line": 1, "severity": 3}]}))
        with pytest.raises(SystemExit, match="'label' must be a string"):
            crosswise.ingest_cases(con, _write(tmp_path, "lbl.json", {"cases": [], "label": 7}))
        with pytest.raises(SystemExit, match="file not found"):
            crosswise.ingest_cases(con, tmp_path / "missing.json")
    finally:
        con.close()
    assert _case_rows(repo) == []


# ---------- 读面：calls 三分类 ----------


def test_report_calls_three_way(tmp_path):
    """面二：edges（SLICE_EDGE_TYPES）× runtime_calls 三分类读面重算。"""
    repo = _mk_repo(tmp_path)
    for fid, qn in (("f1", "pkg.a"), ("f2", "pkg.b"), ("f3", "pkg.c")):
        _add_symbol(repo, fid, qn)
    _add_edge(repo, "f1", "f2")  # a→b 静态有边+观测 → agreed
    _add_edge(repo, "f2", "f3", "CALL_REFERENCE")  # b→c 静态有边未观测 → static_only
    f = _write(tmp_path, "t.json", {
        "traces": [
            {"caller": "pkg.a", "callee": "pkg.b"},  # agreed
            {"caller": "pkg.a", "callee": "pkg.c"},  # observed_only（静态无边）
        ],
        "label": "run-1",
    })
    con = _con(repo)
    try:
        traces.ingest_traces(con, f)
        report = crosswise.crosswise_report(con)
    finally:
        con.close()
    calls = report["calls"]
    assert calls["agreed"] == 1 and calls["observed_only"] == 1
    assert calls["static_only"] == 1 and calls["static_pairs_total"] == 2
    assert calls["observed_pairs"] == 2 and calls["unresolved_pairs"] == 0
    assert calls["labels"] == ["run-1"]


def test_report_calls_missing_table_zero_face(tmp_path):
    """陈旧库（pre-#144 无 runtime_calls 表）优雅零面诚实提示。"""
    repo = _mk_repo(tmp_path)
    con = _con(repo)
    con.execute("DROP TABLE runtime_calls")
    con.commit()
    try:
        report = crosswise.crosswise_report(con)
    finally:
        con.close()
    calls = report["calls"]
    assert calls["agreed"] == 0 and calls["observed_pairs"] == 0
    assert "not present" in calls["note"]


# ---------- 读面：cases 邻域 join ----------


def test_report_cases_join_radius_and_corroboration(tmp_path):
    """面三：file+line 邻域 join（±CASE_LINE_RADIUS）——佐证/漏检/recall 测量。"""
    repo = _mk_repo(tmp_path)
    _add_finding(repo, "swallowed-error", "src/x.py", 10, 12)
    _add_finding(repo, "swallowed-error", "src/x.py", 40, 42)
    f = _write(tmp_path, "c.json", {
        "cases": [
            {"id": "HIT-1", "file": "src/x.py", "line": 14, "summary": "end+2 in radius"},  # 12+3≥14 → 佐证
            {"id": "HIT-2", "file": "src/x.py", "line": 8, "summary": "start-2 in radius"},  # 10-3≤8 → 佐证
            {"id": "MISS-1", "file": "src/x.py", "line": 16, "summary": "end+4 out of radius"},  # 12+3<16 → 漏检
            {"id": "MISS-2", "file": "src/gone.py", "line": 5, "summary": "file without findings"},  # 漏检
        ],
        "label": "audit",
    })
    con = _con(repo)
    try:
        crosswise.ingest_cases(con, f)
        report = crosswise.crosswise_report(con)
    finally:
        con.close()
    cases = report["cases"]
    assert cases["cases_total"] == 4 and cases["corroborated"] == 2 and cases["unmatched"] == 2
    assert cases["findings_total"] == 2 and cases["findings_corroborated"] == 1  # 两案佐证同一 finding
    assert cases["line_radius"] == crosswise.CASE_LINE_RADIUS == 3
    assert {c["id"] for c in cases["corroborated_sample"]} == {"HIT-1", "HIT-2"}
    assert {c["id"] for c in cases["unmatched_sample"]} == {"MISS-1", "MISS-2"}
    assert cases["labels"] == ["audit"]


def test_report_cases_missing_table_zero_face(tmp_path):
    """陈旧库（pre-#269 无 case_index 表）优雅零面诚实提示。"""
    repo = _mk_repo(tmp_path)
    con = _con(repo)
    con.execute("DROP TABLE case_index")
    con.commit()
    try:
        report = crosswise.crosswise_report(con)
    finally:
        con.close()
    cases = report["cases"]
    assert cases["cases_total"] == 0 and cases["unmatched"] == 0
    assert "not present" in cases["note"]


# ---------- 读面：logs 四象限复用 + 聚合 ----------


def test_report_logs_quadrants_reused(tmp_path):
    """面一：logs 四象限复用（ingest logs 后 report.logs 即对账面）。"""
    repo = _mk_repo(tmp_path)
    _add_finding(repo, "debug-print", "src/hot.py", 5, 6, pathology="P1")
    f = _write(tmp_path, "l.json", {
        "events": [
            {"ts": 1, "kind": "k", "module": "src/hot.py", "level": "error", "template": "boom {x}", "attrs": {}},
        ],
        "label": "run",
    })
    con = _con(repo)
    try:
        logs.ingest_logs(con, f)
        report = crosswise.crosswise_report(con)
    finally:
        con.close()
    q = report["logs"]["quadrants"]
    assert q["both"]["count"] == 1 and q["both"]["modules"] == ["src/hot.py"]
    assert report["logs"]["labels"] == ["run"]


def test_report_empty_db_zero_faces_ok(tmp_path):
    """空库全零面 ok（诚实空态非报错）。"""
    repo = _mk_repo(tmp_path)
    con = _con(repo)
    try:
        report = crosswise.crosswise_report(con)
    finally:
        con.close()
    assert report["ok"] is True
    assert report["calls"]["static_pairs_total"] == 0
    assert report["cases"]["cases_total"] == 0
    assert report["logs"]["events_total"] == 0


# ---------- CLI 接线 ----------


def test_cli_crosswise_ingest_and_report(tmp_path, capsys):
    """CLI vrp crosswise：--cases 先摄取后报告，--json 机读面含 ingested 收据。"""
    repo = _mk_repo(tmp_path)
    _add_finding(repo, "swallowed-error", "src/x.py", 10, 12)
    f = _write(tmp_path, "c.json", {
        "cases": [{"id": "A-1", "file": "src/x.py", "line": 11, "severity": "P2", "summary": "confirmed"}],
        "label": "audit",
    })
    parser = cli.build_parser()
    args = parser.parse_args(["crosswise", str(repo), "--cases", str(f), "--json"])
    rc = args.func(args)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["ok"]
    assert out["ingested"]["cases"] == 1 and out["ingested"]["label"] == "audit"
    assert out["cases"]["corroborated"] == 1 and out["cases"]["unmatched"] == 0
    assert _case_rows(repo) == [("audit", "A-1", "src/x.py", 11, "P2", "confirmed")]


def test_cli_crosswise_report_only_text_face(tmp_path, capsys):
    """CLI vrp crosswise 无 --cases：纯报告读面，文本面渲染三面计数。"""
    repo = _mk_repo(tmp_path)
    parser = cli.build_parser()
    args = parser.parse_args(["crosswise", str(repo)])
    rc = args.func(args)
    text = capsys.readouterr().out
    assert rc == 0
    assert "logs face" in text and "calls face" in text and "cases face" in text
    con = _con(repo)
    try:
        assert con.execute("SELECT COUNT(*) FROM case_index").fetchone()[0] == 0  # 零写
    finally:
        con.close()

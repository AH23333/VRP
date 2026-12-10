"""#267 B6-1 测试：vrp logs 中立日志摄取+runtime_logs 表+四象限对账。

全夹具零 GMH 真件（设计稿 §9 纪律——VRP 侧只见中立 JSON）。
"""

import json
import sqlite3
from pathlib import Path

import pytest

from vrp import chat, cli, logs, mcp_server
from vrp import etl as etl_mod

SCHEMA = Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql"


def _mk_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".vrp").mkdir(parents=True)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute("INSERT INTO meta (key, value) VALUES ('git_head', '')")  # M4: 非 git 仓 = ''
    con.commit()
    con.close()
    return repo


def _con(repo: Path) -> sqlite3.Connection:
    return sqlite3.connect(repo / ".vrp" / "facts.db")


def _add_finding(repo: Path, file_path: str, count: int = 1) -> None:
    con = _con(repo)
    for _i in range(count):
        con.execute(
            "INSERT INTO findings (pathology, kind, source, file_path, start_line, end_line, payload_json)"
            " VALUES ('p', 'k', 's2-x', ?, 1, 2, '{}')",
            (file_path,),
        )
    con.commit()
    con.close()


def _write_logs(tmp_path: Path, name: str, payload) -> Path:
    p = tmp_path / name
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


def _rows(repo: Path) -> list[tuple]:
    con = _con(repo)
    try:
        return con.execute(
            "SELECT label, module, kind, level, template, count, first_ts, last_ts"
            " FROM runtime_logs ORDER BY module, kind, level, template"
        ).fetchall()
    finally:
        con.close()


def _ev(module: str, level: str = "error", template: str = "boom {x}", ts: int = 1000, kind: str = "log") -> dict:
    return {"ts": ts, "kind": kind, "module": module, "level": level, "template": template, "attrs": {"x": 1}}


# ---------- 摄取语义 ----------


def test_ingest_aggregates_template_groups(tmp_path):
    """同 (module,kind,level,template) 聚合：count 累计+first/last min/max。"""
    repo = _mk_repo(tmp_path)
    f = _write_logs(tmp_path, "l.json", {
        "label": "run-1",
        "events": [
            _ev("src/a.py", ts=300),
            _ev("src/a.py", ts=100),
            _ev("src/a.py", ts=200),
            _ev("src/a.py", level="warn", ts=50),
        ],
    })
    con = _con(repo)
    result = logs.ingest_logs(con, f)
    con.close()
    assert result["ok"] and result["label"] == "run-1"
    assert result["events"] == 4 and result["stored_groups"] == 2
    assert _rows(repo) == [
        ("run-1", "src/a.py", "log", "error", "boom {x}", 3, 100, 300),
        ("run-1", "src/a.py", "log", "warn", "boom {x}", 1, 50, 50),
    ]


def test_ingest_label_whole_run_replace_idempotent(tmp_path):
    """per label 整批替换：同 label 重导幂等，异 label 并存。"""
    repo = _mk_repo(tmp_path)
    f1 = _write_logs(tmp_path, "l1.json", {"label": "run-1", "events": [_ev("src/a.py"), _ev("src/b.py")]})
    f2 = _write_logs(tmp_path, "l2.json", {"label": "run-1", "events": [_ev("src/a.py")]})
    f3 = _write_logs(tmp_path, "l3.json", {"label": "run-2", "events": [_ev("src/c.py")]})
    con = _con(repo)
    logs.ingest_logs(con, f1)
    logs.ingest_logs(con, f2)
    logs.ingest_logs(con, f3)
    con.close()
    rows = _rows(repo)
    assert len(rows) == 2
    assert {r[0] for r in rows} == {"run-1", "run-2"}
    assert {r[1] for r in rows} == {"src/a.py", "src/c.py"}


def test_ingest_missing_ts_ok(tmp_path):
    """ts 缺省/null → first_ts/last_ts 落 NULL（诚实空非伪造）。"""
    repo = _mk_repo(tmp_path)
    f = _write_logs(tmp_path, "l.json", {
        "events": [
            {"kind": "log", "module": "src/a.py", "level": "info", "template": "t"},
            {"ts": None, "kind": "log", "module": "src/a.py", "level": "info", "template": "t"},
        ],
    })
    con = _con(repo)
    result = logs.ingest_logs(con, f)
    con.close()
    assert result["ok"] and result["stored_groups"] == 1
    assert _rows(repo) == [("unlabeled", "src/a.py", "log", "info", "t", 2, None, None)]


def test_ingest_empty_events_ok(tmp_path):
    repo = _mk_repo(tmp_path)
    f = _write_logs(tmp_path, "l.json", {"events": []})
    con = _con(repo)
    result = logs.ingest_logs(con, f)
    con.close()
    assert result["ok"] and result["events"] == 0 and _rows(repo) == []


def test_ingest_level_enum_enforced(tmp_path):
    repo = _mk_repo(tmp_path)
    f = _write_logs(tmp_path, "l.json", {"events": [_ev("m", level="verbose")]})
    con = _con(repo)
    with pytest.raises(SystemExit, match="'level' must be one of"):
        logs.ingest_logs(con, f)
    con.close()


def test_ingest_invalid_shapes_rejected(tmp_path):
    """形状违例整文件拒绝（诚实失败优于部分采信）。"""
    repo = _mk_repo(tmp_path)
    bad_payloads = [
        {"events": "not-array"},
        {"label": 42, "events": []},
        {"events": ["not-object"]},
        {"events": [{"level": "error"}]},  # template 缺
        {"events": [{"level": "error", "template": ""}]},
        {"events": [{"level": "error", "template": "t", "module": 7}]},
        {"events": [{"level": "error", "template": "t", "kind": 7}]},
        {"events": [{"level": "error", "template": "t", "ts": "2026-01-01"}]},
        {"events": [{"level": "error", "template": "t", "ts": True}]},
        {"events": [{"level": "error", "template": "t", "attrs": "not-object"}]},
    ]
    con = _con(repo)
    for i, payload in enumerate(bad_payloads):
        f = _write_logs(tmp_path, f"bad{i}.json", payload)
        with pytest.raises(SystemExit):
            logs.ingest_logs(con, f)
    con.close()
    assert _rows(repo) == []


def test_ingest_file_not_found(tmp_path):
    repo = _mk_repo(tmp_path)
    con = _con(repo)
    with pytest.raises(SystemExit, match="file not found"):
        logs.ingest_logs(con, tmp_path / "nope.json")
    con.close()


# ---------- 四象限对账真值表 ----------


def test_quadrants_truth_table(tmp_path):
    """四象限真值表：both/dynamic_only/static_only/quiet/static_quiet
    （文件精确 join+目录前缀 join 两语义）。"""
    repo = _mk_repo(tmp_path)
    _add_finding(repo, "src/both.py", count=2)
    _add_finding(repo, "src/staticquiet.py", count=1)
    _add_finding(repo, "pkg/a.py", count=1)
    f = _write_logs(tmp_path, "l.json", {
        "label": "run-1",
        "events": [
            _ev("src/both.py"),                                     # 痛+案 → both
            _ev("src/dyn.py"),                                      # 痛无案 → dynamic_only
            _ev("src/staticquiet.py", level="info"),                # 案无痛 → static_only
            _ev("src/quiet.py", level="info"),                      # 双低 → quiet
            _ev("pkg", level="warn", template="w"),                 # 目录前缀 join pkg/a.py → both
        ],
    })
    con = _con(repo)
    result = logs.ingest_logs(con, f)
    con.close()
    q = result["quadrants"]
    assert q["both"]["count"] == 2
    assert set(q["both"]["modules"]) == {"src/both.py", "pkg"}
    assert q["dynamic_only"]["count"] == 1 and q["dynamic_only"]["modules"] == ["src/dyn.py"]
    assert q["static_only"]["count"] == 1 and q["static_only"]["modules"] == ["src/staticquiet.py"]
    assert q["quiet"]["count"] == 1
    # static_quiet：静态有案文件无任何动态痛声索——staticquiet.py 仅 info 声索
    assert q["static_quiet"]["count"] == 1
    assert q["static_quiet"]["files"] == ["src/staticquiet.py"]
    assert result["static_findings_total"] == 4 and result["static_files_total"] == 3
    detail = {d["module"]: d for d in result["module_details"]}
    assert detail["src/both.py"]["quadrant"] == "both"
    assert detail["src/both.py"]["static_findings"] == 2
    assert detail["pkg"]["static_findings"] == 1  # 目录前缀 join


def test_quadrants_never_logged_file_is_static_quiet(tmp_path):
    """静态有案但零日志声索 → static_quiet（候选未发生）。"""
    repo = _mk_repo(tmp_path)
    _add_finding(repo, "src/never_logged.py", count=3)
    f = _write_logs(tmp_path, "l.json", {"events": [_ev("src/other.py")]})
    con = _con(repo)
    result = logs.ingest_logs(con, f)
    con.close()
    assert result["quadrants"]["static_quiet"] == {"count": 1, "files": ["src/never_logged.py"]}


def test_quadrants_empty_logs_all_static_quiet(tmp_path):
    repo = _mk_repo(tmp_path)
    _add_finding(repo, "a.py")
    f = _write_logs(tmp_path, "l.json", {"events": []})
    con = _con(repo)
    result = logs.ingest_logs(con, f)
    con.close()
    assert result["quadrants"]["static_quiet"]["count"] == 1
    assert result["quadrants"]["quiet"]["count"] == 0


# ---------- OWNED 存续 + 读面 ----------


def test_owned_snapshot_restore(tmp_path):
    """OWNED 存续：runtime_logs 在 OWNED_TABLES 内，snapshot/restore 往返不丢。"""
    src_path = tmp_path / "facts.db"
    con = sqlite3.connect(src_path)
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute(
        "INSERT INTO runtime_logs (label, module, kind, level, template, count, first_ts, last_ts)"
        " VALUES ('r', 'm', 'k', 'error', 't', 3, 1, 2)"
    )
    con.commit()
    con.close()
    snap = etl_mod.snapshot_owned(src_path)
    assert "runtime_logs" in snap  # OWNED_TABLES 成员锁（漏登即红）
    dst = sqlite3.connect(tmp_path / "new.db")
    dst.executescript(SCHEMA.read_text(encoding="utf-8"))
    etl_mod.restore_owned(dst, snap)
    dst.commit()
    row = dst.execute(
        "SELECT label, module, level, template, count FROM runtime_logs"
    ).fetchone()
    dst.close()
    assert row == ("r", "m", "error", "t", 3)


def test_runtime_logs_report_face(tmp_path):
    """读面（MCP/chat 消费）：跨 label 聚合+labels 清单+四象限。"""
    repo = _mk_repo(tmp_path)
    _add_finding(repo, "src/both.py")
    for label, module in (("run-1", "src/both.py"), ("run-2", "src/both.py")):
        f = _write_logs(tmp_path, f"{label}.json", {"label": label, "events": [_ev(module)]})
        con = _con(repo)
        logs.ingest_logs(con, f)
        con.close()
    con = _con(repo)
    report = logs.runtime_logs_report(con)
    con.close()
    assert report["labels"] == ["run-1", "run-2"]
    assert report["quadrants"]["both"]["count"] == 1
    assert report["quadrants"]["both"]["modules"] == ["src/both.py"]
    assert report["events_total"] == 2


def test_runtime_logs_report_table_missing(tmp_path):
    """旧库无 runtime_logs 表 → 诚实空面（非崩溃非伪造）。"""
    p = tmp_path / "facts.db"
    con = sqlite3.connect(p)
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute("DROP TABLE runtime_logs")
    con.commit()
    report = logs.runtime_logs_report(con)
    con.close()
    assert report["labels"] == []
    assert report["module_details"] == []
    assert "not present" in report["note"]


# ---------- CLI/MCP/chat 接线 ----------


def test_cli_logs_wiring(tmp_path, capsys):
    repo = _mk_repo(tmp_path)
    _add_finding(repo, "src/a.py")
    f = _write_logs(tmp_path, "l.json", {"events": [_ev("src/a.py")], "label": "cli-run"})
    parser = cli.build_parser()
    args = parser.parse_args(["logs", str(repo), "--file", str(f), "--json"])
    rc = args.func(args)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["ok"] and out["label"] == "cli-run"
    assert out["quadrants"]["both"]["count"] == 1
    assert _rows(repo) == [("cli-run", "src/a.py", "log", "error", "boom {x}", 1, 1000, 1000)]


def test_cli_logs_text_face(tmp_path, capsys):
    repo = _mk_repo(tmp_path)
    _add_finding(repo, "src/a.py")
    f = _write_logs(tmp_path, "l.json", {"events": [_ev("src/a.py")]})
    parser = cli.build_parser()
    args = parser.parse_args(["logs", str(repo), "--file", str(f)])
    rc = args.func(args)
    text = capsys.readouterr().out
    assert rc == 0
    assert "vrp logs - runtime log evidence ingested" in text
    assert "fix first: src/a.py" in text


def test_cli_logs_missing_facts_rejected(tmp_path):
    repo = tmp_path / "empty"
    (repo / ".vrp").mkdir(parents=True)
    f = _write_logs(tmp_path, "l.json", {"events": []})
    parser = cli.build_parser()
    args = parser.parse_args(["logs", str(repo), "--file", str(f)])
    with pytest.raises(SystemExit, match="facts.db missing"):
        args.func(args)


def test_query_type_registered_in_mcp_and_chat():
    """B6 类型登记：runtime_logs 在 _VRP_QUERY_TYPES 与 CHAT_TOOL_TYPES。"""
    assert "runtime_logs" in mcp_server._VRP_QUERY_TYPES
    assert "runtime_logs" in chat.CHAT_TOOL_TYPES

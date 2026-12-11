import asyncio
import json
import re
import sqlite3
from pathlib import Path

import anyio
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

import vrp
from vrp import etl, mcp_server

SCHEMA = Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql"

# AA1（设计稿 D1）：30→10 分族收敛；#225 +curate_refresh=11。
TOOL_NAMES = {
    "vrp_query",
    "dossier",
    "curate_submit",
    "curate_reject",
    "curate_refresh",
    "tx_preview",
    "tx_submit",
    "tx_run",
    "render",
    "session",
    "enforce",
}


def _mk_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".vrp").mkdir(parents=True)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f1', 'p', 'pkg.calc.total', 'Function', 'total', 'pkg/calc.py', 1, 3, 'h')"
    )
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f2', 'p', 'pkg.calc.double', 'Function', 'double', 'pkg/calc.py', 5, 7, 'h')"
    )
    con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES ('f1', 'f2', 'CALLS', 'structural')")
    con.execute("INSERT INTO meta (key, value) VALUES ('git_head', '')")  # M4: 非 git 仓 = ''
    con.commit()
    con.close()
    (repo / "pkg").mkdir()
    (repo / "pkg" / "calc.py").write_text("def total(a, b):\n    return a + b\n", encoding="utf-8")
    return repo


def _tx_json(tid: str = "tx-mcp", ttype: str = "T2") -> str:
    return json.dumps(
        {
            "id": tid,
            "type": ttype,
            "summary": "mcp test tx",
            "declared_moves": [],
            "edits": [
                {
                    "file": "pkg/calc.py",
                    "op": "modify",
                    "content": "def total(a, b):\n    return a + b + 1\n",
                }
            ],
        }
    )


def _run(coro):
    return asyncio.run(coro)


async def _drive(repo: Path, actions: dict) -> dict:
    """in-process 对打：memory streams + ClientSession + lowlevel server task。"""
    server = mcp_server.build_server(repo)
    results: dict = {}
    async with create_client_server_memory_streams() as (client_streams, server_streams):
        async with ClientSession(*client_streams) as session:
            async with anyio.create_task_group() as tg:
                tg.start_soon(
                    server._lowlevel_server.run,
                    server_streams[0],
                    server_streams[1],
                    server._lowlevel_server.create_initialization_options(),
                )
                await session.initialize()
                try:
                    for key, fn in actions.items():
                        results[key] = await fn(session)
                finally:
                    tg.cancel_scope.cancel()
    return results


async def _tools(session: ClientSession):
    listing = await session.list_tools()
    return {t.name: t for t in listing.tools}


async def _call(session: ClientSession, name: str, args: dict):
    result = await session.call_tool(name, args)
    text = result.content[0].text
    try:
        return json.loads(text)
    except ValueError:
        return {"_raw": text, "_isError": result.is_error}


def test_list_tools_census_and_no_confirm_param(tmp_path):
    repo = _mk_repo(tmp_path)
    tools = _run(_drive(repo, {"tools": _tools}))["tools"]
    assert set(tools) == TOOL_NAMES
    for name, tool in tools.items():
        assert tool.description, f"{name} missing description"
        props = (tool.input_schema or {}).get("properties", {})
        assert "confirm" not in props, f"{name} must not expose confirm"
        assert "repo" not in props, f"{name} must not expose repo (per-repo binding)"


def test_instructions_teach_vrp_query(tmp_path):
    """AA1 引导单源律（codegraph #529）：initialize 响应教新循环（vrp_query 单读工具）。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        return session.initialize_result

    result = _run(_drive(repo, {"init": plan}))["init"]
    instructions = result.instructions or ""
    assert "vrp_query" in instructions
    assert "curate_submit" in instructions
    assert "tx_run" in instructions
    assert "session" in instructions


def test_version_tracks_package():
    """AA1 D3 精化（#377）：MCP 版本位=包版本单源派生（0.2.0 停位漂移根修）。

    三层关系钉：pyproject version ↔ vrp.__version__ ↔ mcp_server._VERSION
    （#355 发版两处 bump 先例由此获守卫；原 0.2.0 字面钉的防静默回退意图
    由关系钉继承并强化——版本随包走永不滞后）。"""
    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version = "([^"]+)"', pyproject, re.MULTILINE)
    assert m, "pyproject version not found"
    assert vrp.__version__ == m.group(1), (
        f"vrp.__version__ {vrp.__version__} != pyproject {m.group(1)}（发版两处 bump 漏一处）"
    )
    assert mcp_server._VERSION == vrp.__version__


def test_vrp_query_chain_over_mcp(tmp_path):
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        search = await _call(session, "vrp_query", {"query_type": "search", "target": "total"})
        fid = search["results"][0]["fid"]
        mod = await _call(session, "vrp_query", {"query_type": "module", "target": "pkg/calc.py"})
        sym = await _call(session, "vrp_query", {"query_type": "symbol", "target": fid})
        facts = await _call(session, "vrp_query", {"query_type": "facts", "target": "SELECT COUNT(*) AS n FROM symbols"})
        arch = await _call(session, "vrp_query", {"query_type": "architecture"})
        path = await _call(session, "vrp_query", {"query_type": "path", "target": "f1->f2"})
        rev = await _call(session, "vrp_query", {"query_type": "path", "target": "f2->f1"})
        return {"search": search, "mod": mod, "sym": sym, "facts": facts, "arch": arch,
                "path": path, "rev": rev}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["search"]["count"] == 1
    assert out["search"]["results"][0]["qualified_name"] == "pkg.calc.total"
    assert out["mod"]["symbols"][0]["fid"] == "f1"
    assert out["sym"]["symbol"]["qualified_name"] == "pkg.calc.total"
    assert out["facts"]["rows"] == [{"n": 2}]
    assert out["arch"]["fallback"] == "dir-aggregation"
    assert out["path"]["found"] is True
    assert out["path"]["hops"] == 1
    assert [p["fid"] for p in out["path"]["path"]] == ["f1", "f2"]
    assert out["path"]["hops_detail"][0]["type"] == "CALLS"
    assert out["rev"]["found"] is False


def test_vrp_query_facts_options(tmp_path):
    """vrp_query facts：options_json 次参数（params 位置绑定+max_rows）。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        return await _call(session, "vrp_query", {
            "query_type": "facts",
            "target": "SELECT qualified_name FROM symbols WHERE name = ?",
            "options_json": json.dumps({"params": json.dumps(["double"]), "max_rows": 5}),
        })

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["rows"] == [{"qualified_name": "pkg.calc.double"}]


def test_vrp_query_callers_offset_over_mcp(tmp_path):
    """#378 callers offset 经 MCP options_json 端到端真分页+非测试方优先。"""
    repo = _mk_repo(tmp_path)
    # 追加测试调用方（qname 更靠前 pkg.a.tf < pkg.calc.total——纯 qname 序会挤掉生产方）
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('tf', 'p', 'pkg.a.tf', 'Function', 'tf', 'tests/test_a.py', 1, 3, 'h')"
    )
    con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES ('tf', 'f2', 'CALLS', 'structural')")
    con.commit()
    con.close()

    async def page(session: ClientSession, offset: int):
        return await _call(session, "vrp_query", {
            "query_type": "callers",
            "target": "f2",
            "options_json": json.dumps({"limit": 1, "offset": offset}),
        })

    async def plan(session: ClientSession):
        return {
            "p0": await page(session, 0),
            "p1": await page(session, 1),
        }

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["p0"]["offset"] == 0
    assert out["p0"]["total"] == 2
    assert [n["fid"] for n in out["p0"]["neighbors"]] == ["f1"]  # 非测试方优先
    assert out["p0"]["truncated"] is True
    assert out["p1"]["offset"] == 1
    assert [n["fid"] for n in out["p1"]["neighbors"]] == ["tf"]
    assert out["p1"]["truncated"] is False


def test_vrp_query_path_target_parse_error(tmp_path):
    """path target 缺 '->' → 成功形状错误（D4：isError 面归零）。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        return await _call(session, "vrp_query", {"query_type": "path", "target": "f1f2"})

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert "from_fid->to_fid" in out["error"]


def test_vrp_query_unknown_type_error(tmp_path):
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        return await _call(session, "vrp_query", {"query_type": "bogus", "target": "x"})

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert "unknown query_type" in out["error"]
    for qt in mcp_server._VRP_QUERY_TYPES:
        assert qt in out["error"], f"valid types must be listed, missing: {qt}"


def test_vrp_query_bad_options_json(tmp_path):
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        return await _call(session, "vrp_query", {"query_type": "search", "target": "x", "options_json": "not json"})

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert "options_json" in out["error"]


def test_vrp_query_bad_option_type(tmp_path):
    """options_json 合法 JSON 但 limit 非整数 → 成功形状错误。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        return await _call(session, "vrp_query", {
            "query_type": "search", "target": "x", "options_json": json.dumps({"limit": "fifty"}),
        })

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert "'limit'" in out["error"]


def test_vrp_query_limit_option_respected(tmp_path):
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        one = await _call(session, "vrp_query", {
            "query_type": "search", "target": "calc", "options_json": json.dumps({"limit": 1}),
        })
        return {"one": one}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["one"]["count"] <= 1 or len(out["one"]["results"]) <= 1


def test_vrp_query_input_bounds(tmp_path):
    """AA2 L5：target 超 10K → 成功形状错误（不炸 server）。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        oversized = await _call(session, "vrp_query", {"query_type": "search", "target": "x" * 10_001})
        return {"oversized": oversized}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert "max 10000" in out["oversized"]["error"]


def test_vrp_query_options_bound(tmp_path):
    """AA2 L5：options_json 超 1 MiB → 成功形状错误。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        huge = await _call(session, "vrp_query", {
            "query_type": "search", "target": "x",
            "options_json": json.dumps({"limit": 1}) + " " * (1 << 20),
        })
        return {"huge": huge}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert "max 1048576" in out["huge"]["error"]


def test_vrp_query_testdebt_ranking(tmp_path):
    """X24 D6 兑现：testdebt 读面进 vrp_query（22 型）；GMH/review agent 消费场景。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        return await _call(session, "vrp_query", {"query_type": "testdebt"})

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["summary"]["candidates_total"] == 2
    assert {item["qualified_name"] for item in out["items"]} == {"pkg.calc.total", "pkg.calc.double"}
    assert out["shown"] == 2


def test_vrp_query_testdebt_limit_truncates_honestly(tmp_path):
    """limit 截断不撒谎：shown 截断但 candidates_total 恒真总数（run_testdebt 契约）。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        capped = await _call(session, "vrp_query", {
            "query_type": "testdebt", "options_json": json.dumps({"limit": 1}),
        })
        return {"capped": capped}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["capped"]["shown"] == 1
    assert out["capped"]["summary"]["candidates_total"] == 2
    assert len(out["capped"]["items"]) == 1


def test_vrp_query_testdebt_weights_validation(tmp_path):
    """weights 走 parse_weights 同一校验：未知键拒绝（CLI/MCP 两端拒绝语义一致）。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        bad = await _call(session, "vrp_query", {
            "query_type": "testdebt",
            "options_json": json.dumps({"weights": {"bogus": 1.0}}),
        })
        wrong_shape = await _call(session, "vrp_query", {
            "query_type": "testdebt", "options_json": json.dumps({"weights": "chg"}),
        })
        return {"bad": bad, "wrong_shape": wrong_shape}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert "unknown weight key 'bogus'" in out["bad"]["error"]
    assert "must be a JSON object" in out["wrong_shape"]["error"]


def _seed_secscan(repo: Path, rows: list[dict]) -> None:
    """EE5 测试夹具：直插 s2-secscan findings（payload 形=vrp/s2_secscan.py scan 契约）。"""
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    for r in rows:
        con.execute(
            "INSERT INTO findings (pathology, kind, source, anchor_fid, related_fid,"
            " file_path, start_line, end_line, payload_json) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "P5", "security-candidate", "s2-secscan", r.get("anchor_fid"),
                None, r["file_path"], r["start_line"], r["end_line"],
                json.dumps(r["payload"], ensure_ascii=False),
            ),
        )
    con.commit()
    con.close()


def _sec_rows() -> list[dict]:
    """三条确定性安全候选：可达 high shell / 不可达 high eval / 不可达 low weak-hash。"""
    return [
        {
            "anchor_fid": "f1", "file_path": "pkg/calc.py", "start_line": 10, "end_line": 10,
            "payload": {
                "rule_id": "py-sec-shell-true", "severity": "high", "language": "py",
                "evidence": "subprocess.run(..., shell=True)",
                "reachable_from_entry": True,
                "entry_chain": ["pkg.mod", "pkg.calc.total"],
            },
        },
        {
            "anchor_fid": "f2", "file_path": "pkg/calc.py", "start_line": 20, "end_line": 20,
            "payload": {
                "rule_id": "py-sec-eval-exec", "severity": "high", "language": "py",
                "evidence": "eval(expr)",
                "reachable_from_entry": False,
                "entry_chain": None,
            },
        },
        {
            "anchor_fid": None, "file_path": "pkg/other.py", "start_line": 1, "end_line": 1,
            "payload": {
                "rule_id": "py-sec-weak-hash", "severity": "low", "language": "py",
                "evidence": "hashlib.md5(s)",
                "reachable_from_entry": False,
                "entry_chain": None,
            },
        },
    ]


def test_vrp_query_sinks_over_mcp(tmp_path):
    """EE5 sinks over the wire：结构重要性排序（可达>严重度>锚名>位置）+全字段。"""
    repo = _mk_repo(tmp_path)
    _seed_secscan(repo, _sec_rows())

    async def plan(session: ClientSession):
        return await _call(session, "vrp_query", {"query_type": "sinks"})

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["total"] == 3
    assert out["returned"] == 3
    assert [s["rule_id"] for s in out["sinks"]] == [
        "py-sec-shell-true", "py-sec-eval-exec", "py-sec-weak-hash",
    ]
    first = out["sinks"][0]
    assert first["anchor"] == "pkg.calc.total"
    assert first["reachable_from_entry"] is True
    assert first["severity"] == "high"
    assert first["file_path"] == "pkg/calc.py"
    assert first["start_line"] == 10
    assert "shell=True" in first["evidence"]
    # 不可达 high 排在可达 high 之后；无锚候选 anchor=None 诚实保留
    assert out["sinks"][1]["reachable_from_entry"] is False
    assert out["sinks"][2]["anchor"] is None


def test_vrp_query_taint_candidates_over_mcp(tmp_path):
    """EE5 taint_candidates over the wire：仅入口可达候选+entry_chain（入口在前）。"""
    repo = _mk_repo(tmp_path)
    _seed_secscan(repo, _sec_rows())

    async def plan(session: ClientSession):
        return await _call(session, "vrp_query", {"query_type": "taint_candidates"})

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["total"] == 1
    assert out["returned"] == 1
    cand = out["candidates"][0]
    assert cand["rule_id"] == "py-sec-shell-true"
    assert cand["anchor"] == "pkg.calc.total"
    assert cand["entry_chain"] == ["pkg.mod", "pkg.calc.total"]


def test_vrp_query_sinks_empty_honest(tmp_path):
    """EE5 诚实空集：s2-secscan 未跑（零 findings）→ 空 list 非错误。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        sinks = await _call(session, "vrp_query", {"query_type": "sinks"})
        taint = await _call(session, "vrp_query", {"query_type": "taint_candidates"})
        return {"sinks": sinks, "taint": taint}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["sinks"]["total"] == 0
    assert out["sinks"]["sinks"] == []
    assert "vrp s2" in out["sinks"]["note"]
    assert out["taint"]["total"] == 0
    assert out["taint"]["candidates"] == []


def test_seams_over_mcp(tmp_path):
    """#143 A 件：seams over the wire（结构缺失诚实降级面）。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        return await _call(session, "vrp_query", {"query_type": "seams"})

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["structure"] == "missing"
    assert "curate structure" in out["note"]


def test_error_json_not_crash(tmp_path):
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        bad_sql = await _call(session, "vrp_query", {"query_type": "facts", "target": "DROP TABLE symbols"})
        unknown_fid = await _call(session, "vrp_query", {"query_type": "symbol", "target": "nope"})
        return {"bad_sql": bad_sql, "unknown_fid": unknown_fid}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert "error" in out["bad_sql"]
    assert "only SELECT/WITH" in out["bad_sql"]["error"]
    assert "error" in out["unknown_fid"]
    assert "unknown fid" in out["unknown_fid"]["error"]


def test_dossier_over_mcp(tmp_path):
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        good = await _call(session, "dossier", {"task": "T2"})
        bad = await _call(session, "dossier", {"task": "T9"})
        return {"good": good, "bad": bad}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    good, bad = out["good"], out["bad"]
    assert good["task"] == "T2"
    assert set(good["views"]) == {
        "architecture", "repo_map_brief", "repomap", "sql_views", "evidence", "summary", "raw_pack",
    }
    # skip_external 默认 True：外部节诚实标注 skipped
    assert good["views"]["architecture"]["status"] == "skipped"
    assert good["views"]["repo_map_brief"]["status"] == "skipped"
    assert good["views"]["raw_pack"]["status"] == "skipped"
    # DB 内生节正常产出
    assert good["views"]["sql_views"]
    assert good["views"]["summary"]["counts"]["symbols"] == 2
    # 产物落盘 + dossier_views 七节落库
    assert (repo / ".vrp" / "dossier.json").exists()
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    try:
        assert con.execute("SELECT COUNT(*) FROM dossier_views").fetchone()[0] == 7
    finally:
        con.close()
    # 未知 task -> error JSON（不炸 server）
    assert "unknown task" in bad["error"]


def test_tx_preview_submit_verdicts(tmp_path):
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        preview = await _call(session, "tx_preview", {"tx_json": _tx_json()})
        submit = await _call(session, "tx_submit", {"tx_json": _tx_json("tx-sub")})
        dup = await _call(session, "tx_submit", {"tx_json": _tx_json("tx-sub")})
        verdicts = await _call(session, "vrp_query", {"query_type": "tx_verdicts"})
        return {"preview": preview, "submit": submit, "dup": dup, "verdicts": verdicts}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["preview"]["ok"] is True
    assert out["preview"]["tid"] == "tx-mcp"
    assert "-    return a + b\n" in out["preview"]["edits"][0]["diff"]
    assert "+    return a + b + 1" in out["preview"]["edits"][0]["diff"]
    assert out["submit"]["submitted"] is True
    assert (repo / ".vrp" / "transactions" / "tx-sub.json").exists()
    assert "error" in out["dup"]
    assert out["verdicts"]["count"] == 0


def test_vrp_query_tx_verdicts_tid_filter(tmp_path):
    """tx_verdicts target=tid：单条过滤命中与未命中错误。"""
    repo = _mk_repo(tmp_path)
    (repo / ".vrp" / "verdicts").mkdir(parents=True)
    (repo / ".vrp" / "verdicts" / "tx-1.json").write_text(json.dumps({
        "tid": "tx-1", "type": "T2", "status": "committed", "verdict_at": "2026-11-20T00:00:00Z",
    }), encoding="utf-8")

    async def plan(session: ClientSession):
        one = await _call(session, "vrp_query", {"query_type": "tx_verdicts", "target": "tx-1"})
        missing = await _call(session, "vrp_query", {"query_type": "tx_verdicts", "target": "tx-nope"})
        return {"one": one, "missing": missing}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert isinstance(out["one"], list) and out["one"][0]["tid"] == "tx-1"
    assert "no verdict for tid" in out["missing"]["error"]


def test_tx_run_t4_gate_never_confirms(tmp_path, monkeypatch):
    """T4 安全闸：tx_run 恒 confirm=False 调 s6 层（agent 不可绕过）。"""
    repo = _mk_repo(tmp_path)
    calls: list[dict] = []

    def fake_transact(repo_arg, path, name, confirm=False, timeout=900):
        calls.append({"confirm": confirm, "path": str(path)})
        return {
            "tid": "tx-t4",
            "type": "T4",
            "summary": "improve",
            "status": "needs_confirmation",
            "failed_gate": None,
            "gates": [],
            "verdict_at": "2026-11-04T00:00:00Z",
            "confidence": "low",
        }

    monkeypatch.setattr(mcp_server.s6_transact, "transact", fake_transact)

    async def plan(session: ClientSession):
        result = await _call(session, "tx_run", {"tx_json": _tx_json("tx-t4", "T4")})
        return result

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert calls and calls[0]["confirm"] is False
    assert out["status"] == "needs_confirmation"
    assert out["type"] == "T4"
    assert (repo / ".vrp" / "transactions" / "tx-t4.json").exists()


def test_tx_run_stages_transaction_then_calls_transact(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    staged: list[Path] = []

    def fake_transact(repo_arg, path, name, confirm=False, timeout=900):
        staged.append(Path(path))
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        assert payload["id"] == "tx-stage"
        return {"tid": "tx-stage", "type": "T1", "status": "committed", "failed_gate": None,
                "gates": [], "verdict_at": "t", "commit": "abc"}

    monkeypatch.setattr(mcp_server.s6_transact, "transact", fake_transact)

    async def plan(session: ClientSession):
        return await _call(session, "tx_run", {"tx_json": _tx_json("tx-stage", "T1")})

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["status"] == "committed"
    assert staged and staged[0].parent == repo / ".vrp" / "transactions"


def test_tx_input_bound_over_mcp(tmp_path):
    """AA2 L5：tx_json 超 1 MiB → 成功形状错误。"""
    repo = _mk_repo(tmp_path)
    huge = _tx_json("tx-huge") + " " * (1 << 20)

    async def plan(session: ClientSession):
        return await _call(session, "tx_run", {"tx_json": huge})

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert "max 1048576" in out["error"]


def test_curate_flow_over_mcp(tmp_path):
    """curate 流 over MCP：submit 验收入库 -> 读回（vrp_query）-> reject 留痕 -> receipt。"""

    slices_ok = json.dumps([{
        "slice_id": "calc-flow",
        "name": "计算线",
        "summary": "total 调 double",
        "steps": [{"fid": "f1", "role": "entry"}, {"fid": "f2", "role": "process"}],
    }], ensure_ascii=False)
    slices_bad = json.dumps([{
        "slice_id": "bad-flow", "name": "n", "summary": "s",
        "steps": [{"fid": "ghost", "role": "entry"}],
    }])
    structure_ok = json.dumps({
        "modules": [{"module_id": "m1", "name": "计算", "responsibility": "算", "symbol_fids": ["f1", "f2"], "layer": "domain"}],
        "layers": [{"name": "domain", "may_depend_on": []}],
    }, ensure_ascii=False)

    async def plan(session: ClientSession):
        accept = await _call(session, "curate_submit", {"kind": "slices", "payload_json": slices_ok})
        reject = await _call(session, "curate_submit", {"kind": "slices", "payload_json": slices_bad})
        st = await _call(session, "curate_submit", {"kind": "structure", "payload_json": structure_ok})
        listing = await _call(session, "vrp_query", {"query_type": "curate_slices"})
        struct = await _call(session, "vrp_query", {"query_type": "curate_structure"})
        arch = await _call(session, "vrp_query", {"query_type": "architecture"})
        sl = await _call(session, "vrp_query", {"query_type": "slice", "target": "calc-flow"})
        callers = await _call(session, "vrp_query", {"query_type": "callers", "target": "f2"})
        veto = await _call(session, "curate_reject", {"kind": "slice", "target_id": "calc-flow", "note": "n"})
        after = await _call(session, "vrp_query", {"query_type": "curate_slices"})
        receipt = await _call(session, "vrp_query", {"query_type": "curate_receipt"})
        return {"accept": accept, "reject": reject, "st": st, "listing": listing, "struct": struct,
                "arch": arch, "sl": sl, "callers": callers, "veto": veto, "after": after,
                "receipt": receipt}

    repo = _mk_repo(tmp_path)
    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["accept"]["status"] == "accepted"
    assert out["accept"]["accepted"] == 1
    assert out["reject"]["status"] == "rejected"
    assert out["reject"]["errors"][0]["code"] == "SLICE_UNKNOWN_FID"
    assert out["st"]["status"] == "accepted"  # structure submit 收据（读回看 struct.status=active）
    assert out["listing"]["slices"][0]["slice_id"] == "calc-flow"
    assert out["listing"]["slices"][0]["steps"] == 2
    assert out["struct"]["status"] == "active"
    assert out["struct"]["payload"]["modules"][0]["module_id"] == "m1"
    assert out["arch"]["source"] == "structure"
    assert out["arch"]["module_edges"] == []  # f1->f2 同属 m1，模块间边不计自身
    assert out["sl"]["status"] == "active"
    assert out["sl"]["steps"][1]["qualified_name"] == "pkg.calc.double"
    assert out["callers"]["neighbors"][0]["fid"] == "f1"
    assert out["veto"]["status"] == "rejected"
    assert out["after"]["slices"][0]["status"] == "rejected"
    # curate_receipt 读 CLI curate() 落盘的 .vrp/curate-receipt.json——MCP submit
    # 路径不写该文件（收据即 curate_submit 返回值，拒绝时带稳定错误码），
    # 诚实语义：无文件 → {"receipt": None} 而非编造。
    assert out["receipt"] == {"receipt": None}
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    try:
        assert con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1
        assert con.execute("SELECT note FROM decisions").fetchone()[0] == "n"
    finally:
        con.close()


def test_render_tools_over_mcp(tmp_path, monkeypatch):
    """render kind 聚合 over MCP：verdicts 快材料 + slice 快材料 + 全量报告（降级不炸）。"""
    from vrp import render as render_mod

    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render_mod, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, payload_json, status) VALUES ('calc-flow', 'n', 's', ?, 'active')",
        (json.dumps({"steps": [{"fid": "f1", "role": "entry"}, {"fid": "f2", "role": "process"}]}),),
    )
    con.commit()
    con.close()
    (repo / ".vrp" / "verdicts").mkdir(parents=True)
    (repo / ".vrp" / "verdicts" / "tx-1.json").write_text(json.dumps({
        "tid": "tx-1", "type": "T2", "status": "needs_confirmation",
        "verdict_at": "2026-11-04T10:00:00+00:00",
    }), encoding="utf-8")

    async def plan(session: ClientSession):
        verdicts = await _call(session, "render", {"kind": "verdicts"})
        sl = await _call(session, "render", {"kind": "slice", "target": "calc-flow"})
        report = await _call(session, "render", {"kind": "report"})
        bad = await _call(session, "render", {"kind": "bogus"})
        return {"verdicts": verdicts, "sl": sl, "report": report, "bad": bad}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["verdicts"]["count"] == 1
    assert out["verdicts"]["t4_pending"][0]["tid"] == "tx-1"
    assert out["sl"]["slice_id"] == "calc-flow"
    assert out["sl"]["mermaid"].startswith("sequenceDiagram")
    assert out["report"]["archify"] is False
    assert any("archify not found" in d for d in out["report"]["degraded"])
    assert (repo / ".vrp" / "report" / "report.html").is_file()
    assert "unknown kind" in out["bad"]["error"]


def test_drift_report_over_mcp(tmp_path):
    """F3 统一漂移查询面 over MCP：submit → drift fresh → 漂移 → 复验标 stale → remap 候选。"""
    slices_ok = json.dumps([{
        "slice_id": "calc-flow",
        "name": "计算线",
        "summary": "total 调 double",
        "steps": [{"fid": "f1", "role": "entry"}, {"fid": "f2", "role": "process"}],
    }], ensure_ascii=False)

    async def plan(session: ClientSession):
        empty = await _call(session, "vrp_query", {"query_type": "drift"})
        st = await _call(session, "curate_submit", {"kind": "slices", "payload_json": slices_ok})
        fresh = await _call(session, "vrp_query", {"query_type": "drift"})
        return {"empty": empty, "st": st, "fresh": fresh}

    repo = _mk_repo(tmp_path)
    # 身份史先行（模拟 F1 ledger：f1 前代 fid-old 已轮换）
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO fid_ledger (fid, project, qualified_name, file_path, first_seen_at)"
        " VALUES ('fid-old', 'p', 'pkg.calc.total', 'pkg/calc.py', 't0')"
    )
    con.commit()
    con.close()

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["empty"]["summary"]["slices_checked"] == 0
    assert out["st"]["status"] == "accepted"
    assert out["st"]["stale"] == {"slices": [], "structure": False}
    assert out["fresh"]["slices"][0]["fresh"] is True
    assert out["fresh"]["summary"]["active_but_drifted"] == []

    # 直插漂移 slice（引用已消亡 fid-old）→ drift 给 ledger remap
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, payload_json, status)"
        " VALUES ('ghost', 'n', 's', ?, 'active')",
        (json.dumps({"steps": [{"fid": "fid-old", "role": "entry"}]}),),
    )
    con.commit()
    con.close()

    async def again(session: ClientSession):
        return await _call(session, "vrp_query", {"query_type": "drift"})

    drifted = _run(_drive(repo, {"plan": again}))["plan"]
    ghost = next(s for s in drifted["slices"] if s["slice_id"] == "ghost")
    assert ghost["fresh"] is False
    assert ghost["remap"] == {"fid-old": "f1"}
    assert drifted["summary"]["active_but_drifted"] == ["ghost"]


def test_cli_drift_wiring(tmp_path, capsys):
    """CLI drift 子命令接线：rc=1 当 stored active 实际漂移（对账跳闸）。"""
    from vrp import cli

    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, payload_json, status)"
        " VALUES ('ghost', 'n', 's', ?, 'active')",
        (json.dumps({"steps": [{"fid": "f1", "role": "entry"}]}),),
    )
    con.commit()
    con.close()

    rc = cli.main(["drift", str(repo)])
    out = capsys.readouterr().out
    assert rc == 0  # f1 存活 → fresh
    assert "drift report" in out

    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("UPDATE slices SET payload_json = ? WHERE slice_id = 'ghost'",
                (json.dumps({"steps": [{"fid": "gone", "role": "entry"}]}),))
    con.commit()
    con.close()

    rc = cli.main(["drift", str(repo)])
    out = capsys.readouterr().out
    assert rc == 1
    assert '"active_but_drifted": [' in out
    assert '"ghost"' in out


def test_cli_mcp_wiring(tmp_path, monkeypatch):
    from vrp import cli

    got: dict = {}
    monkeypatch.setattr(mcp_server, "run_stdio", lambda repo: got.update(repo=repo))
    repo = _mk_repo(tmp_path)
    rc = cli.main(["mcp", str(repo)])
    assert rc == 0
    assert got["repo"] == repo


def test_session_flow_over_mcp(tmp_path, monkeypatch):
    """R3.5' session action 聚合 over MCP：begin（快照+元数据）-> end（diff）-> report（交付）。"""
    from vrp import render as render_mod

    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render_mod, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        begin = await _call(session, "session", {"action": "begin", "target": "trust round"})
        mid = await _call(session, "session", {"action": "begin", "target": "should fail"})  # 活动会话互斥
        end = await _call(session, "session", {"action": "end"})
        report = await _call(session, "session", {"action": "report"})
        bad = await _call(session, "session", {"action": "bogus"})
        return {"begin": begin, "mid": mid, "end": end, "report": report, "bad": bad}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["begin"]["session_id"]
    assert out["begin"]["begin"]["counts"]["symbols"] == 2
    assert "already active" in out["mid"]["error"]
    assert out["end"]["session_id"] == out["begin"]["session_id"]
    assert out["end"]["diff"]["symbols"] == {"begin": 2, "end": 2, "delta": 0}
    assert out["report"]["archify"] is False
    assert out["report"]["verdicts_in_window"] == 0
    assert "unknown action" in out["bad"]["error"]
    sdir = repo / ".vrp" / "sessions" / out["begin"]["session_id"]
    assert (sdir / "report.html").is_file()
    assert (sdir / "begin.db").is_file() and (sdir / "end.db").is_file()


def test_enforce_over_mcp(tmp_path, monkeypatch):
    """S7 enforce over MCP：无 structure 诚实 skipped -> curate_submit -> 执法落 P9（mocked 执法器）。"""
    from vrp import s7_enforce

    structure_ok = json.dumps({
        "modules": [
            {"module_id": "m1", "name": "算", "responsibility": "算", "symbol_fids": ["f1"], "layer": "domain"},
            {"module_id": "m2", "name": "面", "responsibility": "面", "symbol_fids": ["f2"], "layer": "service"},
        ],
        "layers": [
            {"name": "domain", "may_depend_on": []},
            {"name": "service", "may_depend_on": ["domain"]},
        ],
    }, ensure_ascii=False)
    canned = (
        "Contracts: 0 kept, 1 broken.\n\n"
        "Broken contracts\n----------------\n\n"
        "layer: domain must not import service\n--\n\n"
        "domain is not allowed to import service:\n\n"
        "-   pkg.calc -> pkg.calc (l.1)\n"
    )
    monkeypatch.setattr(s7_enforce, "find_import_linter", lambda: "fake-lint-imports")
    monkeypatch.setattr(s7_enforce, "_execute", lambda *args: (1, canned))

    async def plan(session: ClientSession):
        skipped = await _call(session, "enforce", {})  # 尚无 structure
        st = await _call(session, "curate_submit", {"kind": "structure", "payload_json": structure_ok})
        out = await _call(session, "enforce", {})
        return {"skipped": skipped, "st": st, "out": out}

    repo = _mk_repo(tmp_path)
    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert out["skipped"]["status"] == "skipped"
    assert "no ingested structure" in out["skipped"]["reason"]
    assert out["st"]["status"] == "accepted"
    assert out["out"]["status"] == "ok"
    assert out["out"]["findings_written"] == 1
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    try:
        row = con.execute(
            "SELECT pathology, kind, source FROM findings WHERE source = 's7-enforce'"
        ).fetchone()
        assert row == ("P9", "layer-violation", "s7-enforce")
    finally:
        con.close()


def test_tx_submit_malicious_id_stays_in_transactions(tmp_path):
    """R-G M1: tx id 含路径片段时持久层文件名必须 TID_SAFE 清洗，不得逃出 transactions/。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        return await _call(session, "tx_submit", {"tx_json": _tx_json("../escape-probe")})

    out = _run(_drive(repo, {"submit": plan}))["submit"]
    assert out["submitted"] is True, out
    tx_dir = repo / ".vrp" / "transactions"
    persisted = list(tx_dir.glob("*.json"))
    assert len(persisted) == 1, f"expected exactly one persisted tx, got: {persisted}"
    assert not (repo / ".vrp" / "escape-probe.json").is_file(), "path escape outside transactions/"


def test_tx_run_malicious_id_stays_in_transactions(tmp_path):
    """R-G M1: tx_run 先持久后 transact，同一 TID_SAFE 文件名防线。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        return await _call(session, "tx_run", {"tx_json": _tx_json("sub/../../evil-run")})

    _run(_drive(repo, {"run": plan}))["run"]  # transact 自会失败（非 git 仓），只验文件落点
    tx_dir = repo / ".vrp" / "transactions"
    persisted = list(tx_dir.glob("*.json"))
    assert len(persisted) == 1, f"expected exactly one persisted tx, got: {persisted}"
    assert not (repo / ".vrp" / "evil-run.json").is_file(), "path escape outside transactions/"
    assert not (repo / "evil-run.json").is_file(), "path escape outside repo"


def test_mcp_open_facts_rw_closes_handle_on_stale(tmp_path):
    """R-G N2: freshness 硬拒路径必须关闭 sqlite 句柄。

    长驻 MCP 会话每次 stale curate 调用泄一个句柄会在 Windows 上累积文件锁；
    修复前 unlink 探测抛 PermissionError（仅 Windows 有守卫力，其他平台恒绿无害）。
    """
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("UPDATE meta SET value = 'mismatch-head' WHERE key = 'git_head'")
    con.commit()
    con.close()
    try:
        mcp_server._open_facts_rw(repo)
        raise AssertionError("expected RuntimeError from stale facts.db")
    except RuntimeError:
        pass
    (repo / ".vrp" / "facts.db").unlink()  # leaked handle would lock this on Windows


def test_mcp_open_facts_rw_ki_closes_handle(tmp_path, monkeypatch):
    """R-P：_open_facts_rw 窗口 Ctrl-C（KeyboardInterrupt 非 Exception 子类）
    同样走 con.close()（长驻 MCP 会话句柄泄漏在 Windows 上累积文件锁）；
    修前 KI 绕过清理裸逃。unlink 探测同 N2（仅 Windows 有守卫力）。"""
    repo = _mk_repo(tmp_path)

    def _ki(con, repo_):
        raise KeyboardInterrupt()

    monkeypatch.setattr(etl, "check_facts_freshness", _ki)
    try:
        mcp_server._open_facts_rw(repo)
        raise AssertionError("expected KeyboardInterrupt")
    except KeyboardInterrupt:
        pass
    (repo / ".vrp" / "facts.db").unlink()  # leaked handle would lock this on Windows


def test_query_types_count_matches_description(tmp_path):
    """#298 R：description 的 query types 计数与 _VRP_QUERY_TYPES 实数同步（#269 +crosswise 时 20 未跟 21 漂移）。"""
    repo = _mk_repo(tmp_path)

    async def plan(session: ClientSession):
        return await _tools(session)

    tools = _run(_drive(repo, {"tools": plan}))["tools"]
    desc = tools["vrp_query"].description or ""
    assert len(mcp_server._VRP_QUERY_TYPES) == 22
    assert "22 query types" in desc


def test_curate_reject_input_bounds(tmp_path):
    """#298 Q：curate_reject 的 kind/target_id/note 走 MAX_QUERY_INPUT_CHARS 上界（修前 note/target_id 原样落 decisions 表无闸）。"""
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("INSERT INTO structure (payload_json, status, created_at) VALUES ('{}', 'active', 't')")
    con.commit()
    con.close()
    huge = "x" * (10_000 + 1)

    async def plan(session: ClientSession):
        note_bound = await _call(session, "curate_reject", {"kind": "structure", "target_id": "1", "note": huge})
        tid_bound = await _call(session, "curate_reject", {"kind": "structure", "target_id": huge, "note": ""})
        return {"note": note_bound, "tid": tid_bound}

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert "max 10000" in out["note"]["error"]
    assert "max 10000" in out["tid"]["error"]


def test_tx_run_name_input_bounds(tmp_path, monkeypatch):
    """#298 Q：tx_run 的 name 走 MAX_QUERY_INPUT_CHARS 上界（修前 name 落 verdict 档与 post-incident side 库 ns 无闸）。"""
    repo = _mk_repo(tmp_path)
    monkeypatch.setattr(
        mcp_server.s6_transact,
        "transact",
        lambda repo, path, name, confirm=False, timeout=900: {"tid": "tx-name", "status": "committed"},
    )
    huge = "n" * (10_000 + 1)

    async def plan(session: ClientSession):
        return await _call(session, "tx_run", {"tx_json": _tx_json("tx-name", "T1"), "name": huge})

    out = _run(_drive(repo, {"plan": plan}))["plan"]
    assert "max 10000" in out["error"]


def test_main_dispatches_to_stdio(tmp_path, monkeypatch):
    """#362 残余席清偿：main argv→repo 解析→run_stdio 派发→rc 0。"""
    seen = {}

    def fake_stdio(repo):
        seen["repo"] = repo

    monkeypatch.setattr(mcp_server, "run_stdio", fake_stdio)
    assert mcp_server.main([str(tmp_path)]) == 0
    assert seen["repo"] == tmp_path

"""CC3 真值重算器：经真实 MCP 工具面逐题重算（= LLM 眼中工具的返回）。

放 tests/ 而非 vrp/ 的裁决依据：BB5 census（tests/test_parallel_merge_
census.py）钉死 vrp 运行时 asyncio 零使用——MCP 客户端协议驱动属测试/
评估工具面（同 tests/mcp_eval_truth.py 模式），不进运行时包。

防侧信道（docs/评估/A-B评估协议-防侧信道.md）：重算必须经 build_server
+ ClientSession + vrp_query 真实工具面（= LLM 答题完全同面），不绕过
MCP 层直查 sqlite。

用法：tests/test_mcp_eval_cc3.py::test_drift_alarm 经本器对账
vrp/mcp_eval_cc3_questions.json 钉死值；漂移（管道改了答案）时失败
信息含重算值，人工据此重钉 questions.json 并记交接。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path


def recompute_truth(repo: Path) -> dict[str, object]:
    """经真实 MCP 工具面逐题重算真值（= LLM 眼中工具的返回）。

    返回 dict 键 = vrp.mcp_eval_cc3.QUESTION_IDS_CC3。
    """
    import anyio
    from mcp import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    from vrp import mcp_server

    async def _query(session: ClientSession, query_type: str, target: str = "",
                     options_json: str = "{}") -> dict:
        result = await session.call_tool(
            "vrp_query",
            {"query_type": query_type, "target": target, "options_json": options_json},
        )
        payload = json.loads(result.content[0].text)
        if not isinstance(payload, dict):
            raise SystemExit(
                f"mcp_eval_cc3: vrp_query {query_type!r} returned a non-object payload"
            )
        if "error" in payload:
            raise SystemExit(
                f"mcp_eval_cc3: vrp_query {query_type!r} failed: {payload['error']}"
            )
        return payload

    async def _fid_of(session: ClientSession, query: str, suffix: str) -> str:
        """search 拿 fid（qualified_name 带项目前缀，按后缀匹配钉唯一符号）。"""
        res = await _query(session, "search", query)
        for r in res["results"]:
            if r["qualified_name"].endswith(suffix):
                return r["fid"]
        raise SystemExit(f"mcp_eval_cc3: fixture contract broken, no symbol matches {suffix!r}")

    async def _plan(session: ClientSession) -> dict[str, object]:
        truth: dict[str, object] = {}

        sinks = await _query(session, "sinks")
        truth["c01_total_sinks"] = int(sinks["total"])
        truth["c02_rule_ids"] = sorted({s["rule_id"] for s in sinks["sinks"]})

        taint = await _query(session, "taint_candidates")
        truth["c03_reachable_anchors"] = sorted(
            {c["anchor"] for c in taint["candidates"] if c["anchor"]}
        )

        shell = [c for c in taint["candidates"] if c["rule_id"] == "py-sec-shell-true"]
        if len(shell) != 1:
            raise SystemExit(
                f"mcp_eval_cc3: fixture contract broken, expected exactly one"
                f" py-sec-shell-true taint candidate, got {len(shell)}"
            )
        truth["c04_shell_entry_chain"] = list(shell[0]["entry_chain"])

        taint_rules = {c["rule_id"] for c in taint["candidates"]}
        sink_rules = {s["rule_id"] for s in sinks["sinks"]}
        truth["c05_unreachable_rules"] = sorted(sink_rules - taint_rules)

        truth["c06_clean_module_sinks"] = sum(
            1 for s in sinks["sinks"] if s["file_path"] == "sec_app/pure.py"
        )

        sev = {s["rule_id"]: s["severity"] for s in sinks["sinks"]}
        truth["c07_shell_severity"] = sev["py-sec-shell-true"]

        dead = await _query(
            session, "facts", "SELECT qualified_name FROM v_dead_code ORDER BY qualified_name"
        )
        truth["c08_dead_code_sink"] = [r["qualified_name"] for r in dead["rows"]]

        legacy = await _fid_of(session, "legacy_run", "sec_app.legacy.legacy_run")
        sym = await _query(session, "symbol", legacy)
        truth["c09_sink_finding_kind"] = sorted({f["kind"] for f in sym["findings"]})
        return truth

    async def _run() -> dict[str, object]:
        server = mcp_server.build_server(repo)
        truth: dict[str, object] = {}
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
                        truth = await _plan(session)
                    finally:
                        tg.cancel_scope.cancel()
        return truth

    return asyncio.run(_run())

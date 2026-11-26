"""CC2 真值重算器：经真实 MCP 工具面逐题重算（= LLM 眼中工具的返回）。

放 tests/ 而非 vrp/ 的裁决依据：BB5 census（tests/test_parallel_merge_
census.py）钉死 vrp 运行时 asyncio 零使用（as_completed 完成序泄漏教训，
docs/治理/Checklist-并发归并确定性.md）——MCP 客户端协议驱动属测试/评估
工具面（同 tests/test_mcp_server.py 模式），不进运行时包。

用法：tests/test_mcp_eval.py::test_drift_alarm 经本器对账
vrp/mcp_eval_questions.json 钉死值；漂移（管道改了答案）时失败信息含
重算值，人工据此重钉 questions.json 并记交接。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path


def _partition_of(arch: dict, file_path: str) -> str:
    """architecture 目录聚合兜底下：file 所属分区 = 模块路径里最长目录前缀。"""
    best = ""
    for m in arch.get("modules", []):
        p = str(m.get("path", "")).replace("\\", "/").rstrip("/")
        if p and (file_path == p or file_path.startswith(p + "/")) and len(p) > len(best):
            best = p
    if not best:
        raise SystemExit(f"mcp_eval: no architecture partition contains {file_path!r}")
    return best


def recompute_truth(repo: Path) -> dict[str, object]:
    """经真实 MCP 工具面逐题重算真值（= LLM 眼中工具的返回）。

    build_server + ClientSession + vrp_query，与 LLM 答题完全同面；
    不绕过 MCP 层直查 sqlite。返回 dict 键 = vrp.mcp_eval.QUESTION_IDS。
    """
    import anyio
    from mcp import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    from vrp import mcp_server

    async def _query(session: ClientSession, query_type: str, target: str = "") -> dict:
        result = await session.call_tool(
            "vrp_query", {"query_type": query_type, "target": target}
        )
        payload = json.loads(result.content[0].text)
        if not isinstance(payload, dict):
            raise SystemExit(
                f"mcp_eval: vrp_query {query_type!r} returned a non-object payload"
            )
        if "error" in payload:
            raise SystemExit(
                f"mcp_eval: vrp_query {query_type!r} failed: {payload['error']}"
            )
        return payload

    async def _fid_of(session: ClientSession, query: str, suffix: str) -> str:
        """search 拿 fid（qualified_name 带项目前缀，按后缀匹配钉唯一符号）。"""
        res = await _query(session, "search", query)
        for r in res["results"]:
            if r["qualified_name"].endswith(suffix):
                return r["fid"]
        raise SystemExit(f"mcp_eval: fixture contract broken, no symbol matches {suffix!r}")

    async def _plan(session: ClientSession) -> dict[str, object]:
        truth: dict[str, object] = {}

        total = await _query(session, "facts", "SELECT COUNT(*) AS n FROM symbols")
        truth["q01_symbol_count"] = int(total["rows"][0]["n"])

        arch = await _query(session, "architecture")
        truth["q02_module_list"] = [m["path"] for m in arch["modules"]]

        dead = await _query(
            session, "facts", "SELECT qualified_name FROM v_dead_code ORDER BY qualified_name"
        )
        truth["q03_dead_code"] = [r["qualified_name"] for r in dead["rows"]]

        add_item = await _fid_of(session, "add_item", "app.store.add_item")
        callers = await _query(session, "callers", add_item)
        # callers 邻居混有 DEFINES/IMPORTS 边（索引器伪符号 __file__ 节点）——
        # 题面限定 CALLS 边（LLM 按邻居 type 字段过滤，多步链的一部分）。
        truth["q04_callers_of_add_item"] = [
            n["qualified_name"] for n in callers["neighbors"] if n["type"] == "CALLS"
        ]

        run_fid = await _fid_of(session, "run", "app.cli.run")
        callees = await _query(session, "callees", run_fid)
        truth["q05_callees_of_run"] = [n["qualified_name"] for n in callees["neighbors"]]

        main_fid = await _fid_of(session, "main", "app.main.main")
        make_item = await _fid_of(session, "make_item", "app.models.make_item")
        path = await _query(session, "path", f"{main_fid}->{make_item}")
        if not path.get("found"):
            raise SystemExit("mcp_eval: fixture contract broken, main->make_item path not found")
        truth["q06_path_main_to_models"] = [p["qualified_name"] for p in path["path"]]

        truth["q07_partition_of_store"] = _partition_of(arch, "app/store.py")

        untested = await _query(
            session,
            "facts",
            "SELECT s.qualified_name AS qualified_name FROM symbols s"
            " WHERE s.file_path = 'app/store.py' AND s.label = 'Function'"
            " AND NOT EXISTS (SELECT 1 FROM test_linkage t WHERE t.target_fid = s.fid)"
            " ORDER BY s.qualified_name",
        )
        truth["q08_untested_store_function"] = [r["qualified_name"] for r in untested["rows"]]

        similar = await _query(
            session,
            "facts",
            "SELECT a.qualified_name AS qa, b.qualified_name AS qb"
            " FROM findings f JOIN symbols a ON a.fid = f.anchor_fid"
            " JOIN symbols b ON b.fid = f.related_fid"
            " WHERE f.kind = 'similar_to' ORDER BY qa, qb",
        )
        truth["q09_similar_pair"] = sorted(
            name for r in similar["rows"] for name in (r["qa"], r["qb"])
        )

        sym = await _query(session, "symbol", add_item)
        truth["q10_slice_membership"] = [s["slice_id"] for s in sym["slices"]]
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

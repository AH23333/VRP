"""G18（#256，构想v10）：跨仓联邦查询——多 facts.db 只读关联（服务边界分析）。

三红线下的差异化：纯只读（dbpath.ro_connect mode=ro 每库独立连接，零
写入零 ATTACH 共连接）；服务清单声明（--manifest services.json）用户自备
——跨仓边不索引（CBM 按单仓建库），声明面+名字匹配候选面双诚实。

设计裁决（对规格"ATTACH 多库"的诚实偏离）：实施改 Python 侧聚合——
1. ATTACH 需动态别名拼 SQL（r0.symbols 形态），标识符无参数占位符语法，
   过不了 SQL census 守卫（f-string/+/非占位符 % 全禁）；
2. 本规模（千级符号 x N 仓）Python 集合交并零功能损耗；
3. 每库独立 mode=ro 连接比 ATTACH 共连接的只读红线更强。

诚实边界（face/文档同步声明）：
- 跨仓调用边不索引（per-repo CBM）——shared names 是边界候选
  （boundary candidates），不是确认引用；同名也可能是跨仓重复实现，
  确认走人工 review；
- 服务间依赖来自用户声明的 manifest（显式输入），不由代码推断；
- 本仓 dogfood 单仓——消费场景未验证（构想v10 风险注记原样保留）。

rc 语义：恒 0（只读分析面，非闸门——xcheck-explain 先例）；缺 facts.db/
manifest 结构坏 SystemExit；manifest 引用未知仓名诚实记 unknown_refs 不崩。
"""

from __future__ import annotations

import json
from pathlib import Path

from . import dbpath

FACE_SHARED_LIMIT = 20  # face 面 shared names 呈现上限（--json 全量）
FACE_EDGE_LIMIT = 10  # face 面每条 manifest 边 shared names 呈现上限


# --------------------------------------------------------------- 单仓装载


def _load_repo(repo: Path, display: str) -> dict:
    """单仓 facts.db 只读装载：meta/计数/名字→qualified 映射。"""
    facts = repo / ".vrp" / "facts.db"
    if not facts.exists():
        raise SystemExit(f"facts.db missing - run 'vrp run' first: {facts}")
    con = dbpath.ro_connect(facts)
    try:
        meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
        symbols = con.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
        edges = con.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
        findings = con.execute("SELECT COUNT(*) FROM findings").fetchone()[0]
        rows = con.execute(
            "SELECT name, qualified_name FROM symbols"
        ).fetchall()
    finally:
        con.close()
    rows = sorted(rows)  # sqlite 无 ORDER BY 行序不保证——排序钉死确定性
    names: dict[str, list[str]] = {}
    for name, qualified in rows:
        names.setdefault(name, []).append(qualified)
    return {
        "repo": display,
        "path": str(repo),
        "git_head": meta.get("git_head"),
        "etl_at": meta.get("etl_at"),
        "symbols": symbols,
        "edges": edges,
        "findings": findings,
        "names": names,
    }


def _display_names(repos: list[Path]) -> list[str]:
    """仓名=目录名；重名消歧 -2/-3 后缀（输入序，确定性）。"""
    out: list[str] = []
    used: dict[str, int] = {}
    for repo in repos:
        base = repo.name
        n = used.get(base, 0)
        used[base] = n + 1
        out.append(base if n == 0 else f"{base}-{n + 1}")
    return out


# --------------------------------------------------------------- 服务清单声明


def load_manifest(path: Path) -> list[dict]:
    """服务清单（用户自备 JSON）：{"edges": [{"from","to","note"?}]}。
    结构坏 SystemExit（显式输入面单一形态）；未知仓名不在此面（装载后校）。"""
    if not path.is_file():
        raise SystemExit(f"manifest not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"manifest is not valid JSON: {path} ({exc})") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"manifest must be a JSON object: {path}")
    edges = data.get("edges")
    if not isinstance(edges, list):
        raise SystemExit(f"manifest 'edges' must be a list: {path}")
    out: list[dict] = []
    for item in edges:
        if not isinstance(item, dict):
            raise SystemExit(f"manifest edge must be an object: {path}")
        src = item.get("from")
        dst = item.get("to")
        if (not isinstance(src, str) or not src
                or not isinstance(dst, str) or not dst):
            raise SystemExit(
                f"manifest edge needs non-empty 'from'/'to' strings: {path}"
            )
        note = item.get("note")
        if note is not None and not isinstance(note, str):
            raise SystemExit(f"manifest edge 'note' must be a string: {path}")
        out.append({"from": src, "to": dst, "note": note})
    return out


# --------------------------------------------------------------- 联邦编排


def run_xrepo(repos: list[Path], manifest: Path | None = None) -> dict:
    """多仓只读联邦：per-repo 概览+跨仓名字交集+manifest 边界候选。"""
    resolved: list[Path] = []
    seen: set[Path] = set()
    duplicates: list[str] = []
    for repo in repos:
        p = Path(repo).resolve()
        if p in seen:
            duplicates.append(str(p))
            continue
        seen.add(p)
        resolved.append(p)
    display = _display_names(resolved)
    loaded = [
        _load_repo(repo, name) for repo, name in zip(resolved, display, strict=True)
    ]

    # 跨仓名字交集（2+ 仓定义同名 → 边界候选/重复实现候选）
    all_names: set[str] = set()
    for rec in loaded:
        all_names.update(rec["names"].keys())
    shared: list[dict] = []
    for name in sorted(all_names):  # set 迭代序不定——排序后确定性
        holders = sorted(
            (rec for rec in loaded if name in rec["names"]),
            key=lambda rec: rec["repo"],
        )
        if len(holders) < 2:
            continue
        shared.append({
            "name": name,
            "repos": [rec["repo"] for rec in holders],
            "qualified": {rec["repo"]: rec["names"][name]
                          for rec in holders},
        })
    shared.sort(key=lambda s: (-len(s["repos"]), s["name"]))

    manifest_result = None
    if manifest is not None:
        edges = load_manifest(Path(manifest))
        by_display = {rec["repo"]: rec for rec in loaded}
        unknown: set[str] = set()
        edge_results: list[dict] = []
        for edge in edges:
            a = by_display.get(edge["from"])
            b = by_display.get(edge["to"])
            if a is None or b is None:
                for ref in (edge["from"], edge["to"]):
                    if ref not in by_display:
                        unknown.add(ref)
                edge_results.append({
                    "from": edge["from"], "to": edge["to"],
                    "note": edge["note"], "status": "unknown-repo",
                })
                continue
            shared_ab = sorted(set(a["names"]) & set(b["names"]))
            edge_results.append({
                "from": edge["from"], "to": edge["to"],
                "note": edge["note"], "status": "ok",
                "boundary_candidates": len(shared_ab),
                "shared_names": shared_ab,
            })
        manifest_result = {
            "path": str(manifest),
            "edges": edge_results,
            "unknown_refs": sorted(unknown),
        }

    return {
        "repos": [
            {
                "repo": rec["repo"], "path": rec["path"],
                "git_head": rec["git_head"], "etl_at": rec["etl_at"],
                "symbols": rec["symbols"], "edges": rec["edges"],
                "findings": rec["findings"],
            }
            for rec in loaded
        ],
        "shared_names": shared,
        "manifest": manifest_result,
        "duplicates": duplicates,
    }


def render_text(result: dict) -> str:
    """人读面（ASCII 英文；语言裁决：CLI stdout 人读面统一英文）。"""
    lines = [
        f"vrp xrepo - {len(result['repos'])} repos federated (read-only)"
    ]
    for rec in result["repos"]:
        head = (rec["git_head"] or "?")[:7]
        etl = rec["etl_at"] or "?"
        lines.append(f"  repo        : {rec['repo']} ({head}, etl {etl})")
        lines.append(
            f"                symbols {rec['symbols']:,},"
            f" edges {rec['edges']:,}, findings {rec['findings']:,}"
        )
    shared = result["shared_names"]
    lines.append(
        f"  shared names (defined in 2+ repos) : {len(shared)}"
    )
    for entry in shared[:FACE_SHARED_LIMIT]:
        lines.append(f"    {entry['name']} ({', '.join(entry['repos'])})")
        for repo_name, qns in entry["qualified"].items():
            shown = ", ".join(qns[:2]) + (" ..." if len(qns) > 2 else "")
            lines.append(f"      {repo_name} : {shown}")
    if len(shared) > FACE_SHARED_LIMIT:
        lines.append(
            f"    ... {len(shared) - FACE_SHARED_LIMIT} more"
            " (use --json for the full list)"
        )
    manifest = result.get("manifest")
    if manifest is None:
        lines.append(
            "  manifest    : not provided - overview and shared names only"
            " (use --manifest <services.json> to declare cross-repo edges)"
        )
    else:
        lines.append(f"  manifest    : {manifest['path']}")
        if manifest["unknown_refs"]:
            lines.append(
                "    unknown repo refs: " + ", ".join(manifest["unknown_refs"])
            )
        for edge in manifest["edges"]:
            note = f" ({edge['note']})" if edge.get("note") else ""
            head = f"    {edge['from']} -> {edge['to']}{note}"
            if edge["status"] != "ok":
                lines.append(head + " : unknown repo (skipped)")
                continue
            lines.append(
                head + f" : {edge['boundary_candidates']} boundary candidates"
            )
            top = ", ".join(edge["shared_names"][:FACE_EDGE_LIMIT]) or "-"
            lines.append(
                f"      shared names (top {FACE_EDGE_LIMIT}): {top}"
            )
    if result.get("duplicates"):
        lines.append(
            "  duplicates  : " + ", ".join(result["duplicates"])
            + " (deduplicated)"
        )
    lines.append(
        "  reading guide: cross-repo calls are not indexed (per-repo CBM);"
        " shared names are boundary candidates, not confirmed references."
    )
    return "\n".join(lines)

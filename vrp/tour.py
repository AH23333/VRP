"""T11（构想v12）：代码导览报告——面向新人的模块导览。

curate 消费面新增导览模板（curated 数据已有，叙事模板不同——与
v10-E14 skill 区分：这是**输出产物**非操作协议）。形态参照：VS Code
Code Tour（导览步骤化）；Diátaxis tutorial（教学文档结构——由浅入深）。

数据源：facts.db `structure` 表 active 载荷（curate 产物，模块
name/responsibility 人写语义单源直引——**每模块一句话职责**）+
`symbols` join（成员符号 → 文件分布/代表符号——新人具体锚点）。

**建议阅读顺序**（deterministic，教学序=由浅入深）：
1. 层拓扑序——`layers[].may_depend_on` 方向：X 依赖 Y 则 Y 先读
   （被依赖的地基先读；Kahn 拓扑+字典序 tie-break；环诚实保留原序
   不猜——结构契约层间无环是 curate 验证面）；
2. 层内符号数升序（小模块先读——教程"从小可消化的开始"），
   平局 module_id 字典序。

rc 语义：报告面恒 0；structure 缺失诚实退出（先跑 curate）。
确定性：只读查询零写入；同 facts.db → 同输出（无时间戳全排序）。

#223 archify v3.3.0 story #1036 概念吸收：`--html` opt-in 写静态
walkthrough 页（.vrp/report/tour.html）——**唯一写面**（CLI flag
显式触发，默认路径仍只读零写入不变量）；render_html 与 render_text
同数据同诚实面（stale 回退/全空解析两 WARNING 原样进 HTML）；页内
锚点 #step-N（#222 slug 纪律）；无时间戳确定性（同 facts.db 同字节）。

#215 dogfood 考古演练修复：stale structure 静默回退曾产出全 0 symbols
骨架 rc=0 零警告（"空曲线是说谎"红线违反——225 fids 100% 失效实测）。
修复=结构元数据（status/created_at）+fid 解析率显式披露，render 在
stale 回退与全空解析两情形输出响亮 WARNING（rc 仍 0——报告面语义，
骨架可读性保留，谎言变披露的 caveat）；repo 路径 resolve（`vrp tour .`
标题 Path(".").name="" 空置修复）。
"""

from __future__ import annotations

import html
import json
import sqlite3
from pathlib import Path

from . import dbpath
from . import render_theme

REPRESENTATIVE_CAP = 5  # 每模块代表符号数
TOP_FILES_CAP = 3  # 每模块主要文件数


def _connect_ro(repo: Path) -> sqlite3.Connection:
    db = Path(repo) / ".vrp" / "facts.db"
    if not db.exists():
        raise SystemExit(f"facts.db missing - run 'vrp run' first: {db}")
    return dbpath.ro_connect(db)


def _load_structure(con: sqlite3.Connection) -> tuple[dict, dict]:
    """structure 载荷+元数据（status/created_at）；无 active 回退最新一条
    （回退不删除披露——status 原样上浮，render 层警告）；全缺诚实退出。"""
    row = con.execute(
        "SELECT payload_json, status, created_at FROM structure"
        " WHERE status='active' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        row = con.execute(
            "SELECT payload_json, status, created_at FROM structure"
            " ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if row is None:
        raise SystemExit("no curated structure in facts.db - run curate first")
    payload = json.loads(row[0])
    mods = payload.get("modules") if isinstance(payload, dict) else None
    if not isinstance(mods, list) or not mods:
        # #292 C14 同族：mods=42（truthy 非 list）原穿过后 run_tour 迭代
        # 崩（render_report 链上只捕 SystemExit——击穿即崩整报告）
        raise SystemExit("curated structure has no modules")
    return payload, {"status": row[1], "created_at": row[2]}


def _layer_order(payload: dict) -> list[str]:
    """层拓扑序（被依赖者先读）：Kahn+字典序 tie-break；环残余按字典序
    尾附（curate 契约层间无环，残余是防御呈现非预期路径）。"""
    raw_layers = payload.get("layers")
    # #292 C14 同族：畸形容器/元素（42/非 dict/非 str name）过滤，不崩
    layers = [l for l in (raw_layers if isinstance(raw_layers, list) else [])
              if isinstance(l, dict) and isinstance(l.get("name"), str) and l["name"]]
    deps: dict[str, list[str]] = {}
    for l in layers:
        may = l.get("may_depend_on")
        deps[l["name"]] = [d for d in (may if isinstance(may, list) else [])
                           if isinstance(d, str)]
    order: list[str] = []
    pending = dict(deps)
    while pending:
        ready = sorted(n for n, d in pending.items() if not d)
        if not ready:
            order.extend(sorted(pending))
            break
        for n in ready:
            order.append(n)
            del pending[n]
        for n in pending:
            pending[n] = [d for d in pending[n] if d in pending]
    return order


def run_tour(repo: Path) -> dict:
    """`vrp tour` 入口。"""
    repo = Path(repo).resolve()
    con = _connect_ro(repo)
    try:
        payload, structure_meta = _load_structure(con)
        # #292 C14 同族：_load_structure 保证容器 list 非空，元素形状仍自由
        # （golden 直写 structure 无校验/外部 SQL）——dict 且 module_id 为
        # 非空 str 才消费（module_id 进 sorted 键，类型混排会崩排序）
        modules = [m for m in payload["modules"]
                   if isinstance(m, dict) and isinstance(m.get("module_id"), str)
                   and m["module_id"]]
        # #291/#292 fid 多归属语义：同 fid 多模块声明全并入（并集不猜）；
        # 字典单值覆盖会把共享符号静默错归最后声明模块
        fid_mod: dict[str, list[str]] = {}
        for m in modules:
            raw_fids = m.get("symbol_fids")
            for fid in (raw_fids if isinstance(raw_fids, list) else []):
                if not isinstance(fid, str):
                    continue
                owners = fid_mod.setdefault(fid, [])
                if m["module_id"] not in owners:
                    owners.append(m["module_id"])
        marks = ",".join("?" * len(fid_mod)) or "''"
        members: dict[str, list[dict]] = {m["module_id"]: [] for m in modules}
        if fid_mod:
            for fid, name, fp in con.execute(
                f"SELECT fid, name, file_path FROM symbols WHERE fid IN ({marks})",
                sorted(fid_mod),
            ):
                for mid in fid_mod[fid]:  # 多归属：符号并入全部声明模块
                    members[mid].append({"name": name or "", "file": fp or ""})
        structure_meta["fids_total"] = len(fid_mod)
        structure_meta["fids_resolved"] = sum(len(v) for v in members.values())
        layer_seq = _layer_order(payload)
        layer_rank = {n: i for i, n in enumerate(layer_seq)}
        # 阅读序：层拓扑序 → 层内符号数升序 → module_id 字典序
        enriched = []
        for m in modules:
            mid = m["module_id"]
            mem = members[mid]
            file_counts: dict[str, int] = {}
            for s in mem:
                if s["file"]:
                    file_counts[s["file"]] = file_counts.get(s["file"], 0) + 1
            top_files = sorted(file_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_FILES_CAP]
            enriched.append({
                "module_id": mid,
                "name": m.get("name", mid),
                "responsibility": m.get("responsibility", ""),
                "layer": m.get("layer", ""),
                "symbols": len(mem),
                "top_files": [{"file": f, "count": c} for f, c in top_files],
                "representatives": sorted({s["name"] for s in mem if s["name"]})[:REPRESENTATIVE_CAP],
            })
        ordered = sorted(
            enriched,
            key=lambda e: (layer_rank.get(e["layer"], len(layer_rank)), e["symbols"], e["module_id"]),
        )
        for i, e in enumerate(ordered, 1):
            e["reading_step"] = i
        return {
            "repo": str(repo),
            "modules": len(ordered),
            "layers": layer_seq,
            "structure": structure_meta,
            "tour": ordered,
            "note": "newcomer module tour from curated structure - reading order:"
            " layer topo (depended-on first) then ascending symbol count"
            " (small modules first, tutorial style); responsibility text is"
            " curated human semantics (single source)",
        }
    finally:
        con.close()


def render_text(result: dict) -> str:
    """人读呈现：导览正文（阅读序+每模块一句话职责+具体锚点）。
    VS Code Code Tour 步骤化形态：Step N 标号逐模块。
    诚实披露：非 active structure 回退与全空 fid 解析两情形响亮 WARNING
    （骨架可读性保留——谎言变披露的 caveat，rc 仍 0 报告面语义）。"""
    lines = [f"# Code tour - {Path(result['repo']).name}"]
    lines.append(
        f"newcomer module tour: {result['modules']} modules,"
        f" {len(result['layers'])} layers (reading order: foundations first,"
        " then small modules before large)"
    )
    st = result.get("structure") or {}
    status = st.get("status", "active")
    if status != "active":
        created = str(st.get("created_at", ""))[:10]
        lines.append(
            f"WARNING: structure status={status} (created {created}) - module"
            " contents may not match current symbols; re-run 'vrp curate-auto'"
        )
    fids_total = st.get("fids_total", 0)
    fids_resolved = st.get("fids_resolved", 0)
    if fids_total and not fids_resolved:
        lines.append(
            f"WARNING: 0/{fids_total} structure symbol fids resolve in current"
            " facts.db - tour shows skeleton only; re-run 'vrp curate-auto'"
        )
    lines.append("")
    for step in result["tour"]:
        lines.append(
            f"## Step {step['reading_step']}: {step['name']} ({step['module_id']})"
            f" [{step['layer'] or 'no layer'}]"
        )
        resp = step["responsibility"] or "(no curated responsibility yet)"
        lines.append(f"{resp}")
        bits = [f"{step['symbols']} symbols"]
        if step["top_files"]:
            bits.append("main files: " + ", ".join(
                f"{f['file']} ({f['count']})" for f in step["top_files"]))
        if step["representatives"]:
            bits.append("representatives: " + ", ".join(step["representatives"]))
        lines.append(" | ".join(bits))
        lines.append("")
    return "\n".join(lines)


def render_html(result: dict) -> str:
    """HTML walkthrough 形态（#223 archify v3.3.0 story #1036 概念吸收）。

    静态单页（report.html 同家族极简 system-ui CSS）；Step N 步骤卡纵向
    序列=导览 walkthrough；顶部步骤导航页内锚点 #step-N（#222 slug 纪律：
    互链断锚强校验同守）。诚实披露与 render_text 同条件同文案（stale 回退/
    全空 fid 解析两 WARNING）——同数据两形态零谎面。确定性：无时间戳，
    同 facts.db → 同字节（内容全转义，人写语义安全嵌入）。"""
    esc = html.escape
    st = result.get("structure") or {}
    warnings: list[str] = []
    if st.get("status", "active") != "active":
        created = str(st.get("created_at", ""))[:10]
        warnings.append(
            f"WARNING: structure status={st.get('status', '')} (created {created})"
            " - module contents may not match current symbols; re-run"
            " 'vrp curate-auto'"
        )
    if st.get("fids_total", 0) and not st.get("fids_resolved", 0):
        warnings.append(
            f"WARNING: 0/{st.get('fids_total', 0)} structure symbol fids resolve"
            " in current facts.db - tour shows skeleton only; re-run"
            " 'vrp curate-auto'"
        )
    repo_name = esc(Path(result["repo"]).name)
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        f"<title>Code tour - {repo_name}</title>",
        "<style>",
        render_theme.theme_css_block("ledger"),
        ("body{font-family:var(--font-body);max-width:960px;margin:2.5rem auto;"
         "padding:0 1.5rem;color:var(--txt);background:var(--bg)}"),
        ("h1,h2{font-family:var(--font-display);border-bottom:2px solid var(--txt);"
         "padding-bottom:.35rem}"),
        ".meta{color:var(--muted);font-size:.85rem;font-family:var(--font-mono)}",
        (".warning{background:var(--caution-soft);border:1px solid var(--caution);"
         "color:var(--caution);padding:.5rem .8rem;border-radius:3px}"),
        "ol.steps li{margin:.25rem 0}",
        "a{color:var(--accent)}",
        "</style>",
        "</head>",
        "<body>",
        f"<h1>Code tour - {repo_name}</h1>",
        f'<p class="meta">newcomer module tour: {result["modules"]} modules,'
        f" {len(result['layers'])} layers (reading order: foundations first,"
        " then small modules before large)</p>",
    ]
    parts.extend(f'<p class="warning">{esc(w)}</p>' for w in warnings)
    parts.append('<ol class="steps">')
    for step in result["tour"]:
        parts.append(
            f'<li><a href="#step-{step["reading_step"]}">'
            f"Step {step['reading_step']}: {esc(step['name'])}"
            f" ({esc(step['module_id'])})</a></li>"
        )
    parts.append("</ol>")
    for step in result["tour"]:
        resp = step["responsibility"] or "(no curated responsibility yet)"
        bits = [f"{step['symbols']} symbols"]
        if step["top_files"]:
            bits.append(
                "main files: "
                + ", ".join(f"{f['file']} ({f['count']})" for f in step["top_files"])
            )
        if step["representatives"]:
            bits.append("representatives: " + ", ".join(step["representatives"]))
        parts.append(
            f'<h2 id="step-{step["reading_step"]}">'
            f"Step {step['reading_step']}: {esc(step['name'])}"
            f" ({esc(step['module_id'])})"
            f' <span class="meta">[{esc(step["layer"] or "no layer")}]</span></h2>'
        )
        parts.append(f"<p>{esc(resp)}</p>")
        parts.append(f'<p class="meta">{esc(" | ".join(bits))}</p>')
    parts.extend(["</body>", "</html>", ""])
    return "\n".join(parts)

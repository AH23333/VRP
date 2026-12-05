"""R3' render 测试：IR 生成 + Mermaid 源 + 报告复现性 + 降级路径。

R6' 增：staleness 横幅（M4 不对称修复）+ 渲染输出清理（孤儿修复）。
R7' 增：L1/L2 多级下钻；R7'(2) 增：模块交互图链（chain/ 三段式原子提交，
成功替代 L1/L2，失败降级记录诚实标注）。
"""

import json
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from vrp import procs
from vrp import render
from vrp import render_chain
from vrp import s6_transact
from vrp import tour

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


def _seed(repo: Path) -> None:
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    for i, name in enumerate(("a", "b", "c")):
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
            " VALUES (?, 'p', ?, 'Function', ?, ?, ?, ?, 'h')",
            (f"fid-{name}", f"pkg.{name}", name, "pkg/x.py", i + 1, i + 3),
        )
    con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES ('fid-a', 'fid-b', 'CALLS', 'structural')")
    con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES ('fid-b', 'fid-c', 'CALLS', 'structural')")
    con.execute(
        "INSERT INTO findings (pathology, kind, source, file_path, start_line, payload_json)"
        " VALUES ('P1', 'k', 's2-astgrep', 'pkg/x.py', 2, '{}')"
    )
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, payload_json, status) VALUES ('flow', '线', 's', ?, 'active')",
        (json.dumps({
            "steps": [{"fid": "fid-a", "role": "entry"}, {"fid": "fid-b"}, {"fid": "fid-c", "role": "persist"}],
            "acts": [{"name": "幕一", "from_step": 0, "to_step": 1}],
        }),),
    )
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({
            "modules": [
                {"module_id": "m1", "name": "甲", "responsibility": "负责一", "symbol_fids": ["fid-a", "fid-b"], "layer": "domain"},
                {"module_id": "m2", "name": "乙", "responsibility": "负责二", "symbol_fids": ["fid-c"], "layer": "service"},
            ],
            "layers": [
                {"name": "domain", "may_depend_on": []},
                {"name": "service", "may_depend_on": ["domain"]},
            ],
        }),),
    )
    con.commit()
    con.close()


def _mk_verdict(repo: Path, tid: str = "tx-1", status: str = "needs_confirmation",
                verdict_at: str = "2026-11-04T10:00:00+00:00") -> None:
    d = repo / ".vrp" / "verdicts"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{tid}.json").write_text(json.dumps({
        "tid": tid, "type": "T2-rename", "summary": "s", "status": status,
        "verdict_at": verdict_at, "gates": [], "confidence": 0.9,
    }), encoding="utf-8")


def _ro_con(repo: Path) -> sqlite3.Connection:
    db = repo / ".vrp" / "facts.db"
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


# ----------------------------------------------------------------- IR 层


def test_architecture_ir_from_structure(tmp_path):
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = _ro_con(repo)
    ir, _ = render.build_architecture_ir(repo, con)
    con.close()
    assert ir["diagram_type"] == "architecture"
    ids = [c["id"] for c in ir["components"]]
    assert ids == ["m1", "m2"]  # 层序优先（domain < service）
    assert all(c["pos"] and c["size"] for c in ir["components"])  # 渲染必需
    labels = [b["label"] for b in ir["boundaries"]]
    assert labels == ["domain", "service"]
    conns = {(c["from"], c["to"]) for c in ir["connections"]}
    assert ("m1", "m2") in conns  # 跨模块实测边聚合


def test_fid_to_mod_map_multi_module_overlap_keeps_all_owners():
    """#292 C1（#291 同族）：同 fid 被多模块声明（curate 拒重叠但 golden
    fixture 直写 structure 无校验、外部 SQL 可达）时全归属并集，不猜不覆盖。"""
    payload = {"modules": [
        {"module_id": "M1", "symbol_fids": ["f1"]},
        {"module_id": "M2", "symbol_fids": ["f1", "f2"]},
    ]}
    fm = render._fid_to_mod_map(payload)
    assert fm["f1"] == ["M1", "M2"]  # 保序去重：后者不覆盖前者
    assert fm["f2"] == ["M2"]


def test_architecture_ir_multi_owner_fid_edge_not_lost(tmp_path):
    """#292 C1 端到端：多归属 fid 的真实跨模块边不因字典单值覆盖丢失
    （覆盖+自环排除 = L0 图静默丢边）。"""
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    # fid-b 同时归 m1/m2：fid-a->fid-b 单值覆盖会把边错归 (m2,m2) 自环排除
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({
            "modules": [
                {"module_id": "m1", "name": "甲", "responsibility": "r", "symbol_fids": ["fid-a", "fid-b"], "layer": "domain"},
                {"module_id": "m2", "name": "乙", "responsibility": "r", "symbol_fids": ["fid-b", "fid-c"], "layer": "service"},
            ],
            "layers": [
                {"name": "domain", "may_depend_on": []},
                {"name": "service", "may_depend_on": ["domain"]},
            ],
        }),),
    )
    con.commit()
    con.close()
    con = _ro_con(repo)
    ir, _ = render.build_architecture_ir(repo, con)
    con.close()
    conns = {(c["from"], c["to"]) for c in ir["connections"]}
    assert ("m1", "m2") in conns  # 多归属并集展开：跨模块边保留


def test_architecture_ir_dir_fallback(tmp_path):
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f1', 'p', 'q', 'Function', 'n', 'pkg/x.py', 1, 3, 'h')"
    )
    con.commit()
    con.close()
    con = _ro_con(repo)
    ir, _ = render.build_architecture_ir(repo, con)
    con.close()
    assert ir["meta"]["title"].startswith("L0 directory")
    assert ir["connections"] == [] and ir["boundaries"] == []
    assert any(c["id"] == "pkg" for c in ir["components"])


def test_architecture_ir_rejected_structure_falls_back(tmp_path):
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("UPDATE structure SET status = 'rejected'")
    con.commit()
    con.close()
    con = _ro_con(repo)
    ir, _ = render.build_architecture_ir(repo, con)
    con.close()
    assert ir["meta"]["title"].startswith("L0 directory")  # 非 active 不用


def test_sequence_ir(tmp_path):
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = _ro_con(repo)
    ir = render.build_sequence_ir(repo, con, "flow")
    con.close()
    assert [p["id"] for p in ir["participants"]] == ["a", "b", "c"]
    # sublabel=文件名非全路径（archify 缩字下限仍超宽即拒，深路径仓可越限）
    assert all(p["sublabel"] == "x.py" for p in ir["participants"])
    assert len(ir["messages"]) == 2
    assert ir["messages"][0]["y"] == 160 and ir["messages"][1]["y"] == 210  # 等距
    assert ir["segments"][0]["label"] == "幕一"


def test_sequence_ir_unknown_slice(tmp_path):
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = _ro_con(repo)
    with pytest.raises(SystemExit, match="unknown or inactive"):
        render.build_sequence_ir(repo, con, "nope")
    con.close()


def test_sequence_ir_nondict_payload_skips_not_crashes(tmp_path):
    """R-X：合法 JSON 非 dict payload 走 docstring 的 SystemExit 契约（调用方跳过该
    slice），非裸 AttributeError——旧代码会击穿 render_report 的 except SystemExit
    跳过面崩整报告。"""
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, status, payload_json)"
        " VALUES ('nondict', 'n', 's', 'active', '[1, 2]')"
    )
    con.commit()
    con.close()
    con = _ro_con(repo)
    with pytest.raises(SystemExit, match="corrupt payload"):
        render.build_sequence_ir(repo, con, "nondict")
    con.close()


def test_sequence_ir_malformed_steps_skip_not_crash(tmp_path):
    """#292 C5（R-X 契约扩展）：steps 畸形（None/非数组/元素非 dict）→
    SystemExit（调用方 except SystemExit 跳过该 slice），非裸
    AttributeError/TypeError 崩整报告。"""
    repo = _mk_repo(tmp_path)
    _seed(repo)
    for sid, steps in (("bad-str", ["oops"]), ("bad-none", None), ("bad-int", 42),
                       ("bad-elem", [{"fid": "fid-a"}, None])):
        con = sqlite3.connect(repo / ".vrp" / "facts.db")
        con.execute(
            "INSERT INTO slices (slice_id, name, summary, status, payload_json)"
            " VALUES (?, 'n', 's', 'active', ?)",
            (sid, json.dumps({"steps": steps})),
        )
        con.commit()
        con.close()
        con = _ro_con(repo)
        with pytest.raises(SystemExit, match="steps must be a non-empty array of objects"):
            render.build_sequence_ir(repo, con, sid)
        con.close()


def test_sequence_ir_malformed_acts_skip_not_crash(tmp_path):
    """#292 C5：acts 畸形（非数组/元素非 dict）→ SystemExit 契约同 steps。"""
    repo = _mk_repo(tmp_path)
    _seed(repo)
    for sid, acts in (("bad-acts", ["oops"]), ("bad-acts-int", 42)):
        con = sqlite3.connect(repo / ".vrp" / "facts.db")
        con.execute(
            "INSERT INTO slices (slice_id, name, summary, status, payload_json)"
            " VALUES (?, 'n', 's', 'active', ?)",
            (sid, json.dumps({"steps": [{"fid": "fid-a"}, {"fid": "fid-b"}], "acts": acts})),
        )
        con.commit()
        con.close()
        con = _ro_con(repo)
        with pytest.raises(SystemExit, match="acts must be an array of objects"):
            render.build_sequence_ir(repo, con, sid)
        con.close()


def test_sequence_ir_acts_null_renders_without_segments(tmp_path):
    """#292 C5：acts=null 与缺席同义（curate：acts is not None 才校验），
    正常渲染无分幕，不崩。"""
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, status, payload_json)"
        " VALUES ('acts-null', 'n', 's', 'active', ?)",
        (json.dumps({"steps": [{"fid": "fid-a"}, {"fid": "fid-b"}], "acts": None}),),
    )
    con.commit()
    con.close()
    con = _ro_con(repo)
    ir = render.build_sequence_ir(repo, con, "acts-null")
    con.close()
    assert ir["segments"] == []
    assert len(ir["messages"]) == 1


def test_timeline_ir(tmp_path):
    verdicts = [
        {"tid": "tx-1", "type": "T2", "status": "committed", "verdict_at": "2026-11-04T10:00:00+00:00"},
        {"tid": "tx-2", "type": "T4", "status": "needs_confirmation", "verdict_at": "2026-11-04T11:00:00+00:00"},
    ]
    ir = render.build_timeline_ir(verdicts)
    assert ir["diagram_type"] == "timeline"
    assert ir["meta"]["evidence"] == "observed"  # archify 枚举
    kinds = [e["kind"] for e in ir["events"]]
    assert kinds == ["recovery", "alert"]


def test_sarif(tmp_path):
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = _ro_con(repo)
    sarif = render.build_sarif(repo, con, "test")
    con.close()
    assert sarif["version"] == "2.1.0"
    run = sarif["runs"][0]
    assert run["tool"]["driver"]["name"] == "vrp" and run["tool"]["driver"]["version"] == "test"
    assert run["results"][0]["ruleId"] == "P1"
    loc = run["results"][0]["locations"][0]["physicalLocation"]
    assert loc["artifactLocation"]["uri"] == "pkg/x.py" and loc["region"]["startLine"] == 2
    assert "properties" not in run  # 未超 cap 无截断标注


def test_sarif_truncation_annotated(tmp_path):
    """R-C F-2：SARIF 超过 SARIF_FINDINGS_CAP 时截断，run properties 诚实标注总数。"""
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    cap = render.SARIF_FINDINGS_CAP
    con.executemany(
        "INSERT INTO findings (pathology, kind, source, file_path, start_line, payload_json)"
        " VALUES ('P9', 'k', 's2-astgrep', ?, ?, '{}')",
        [(f"pkg/f{i}.py", i + 1) for i in range(cap + 5)],
    )
    con.commit()
    con.row_factory = sqlite3.Row
    total = con.execute(
        "SELECT COUNT(*) FROM findings WHERE file_path IS NOT NULL AND file_path != ''"
    ).fetchone()[0]
    assert total > cap  # 前置：确已超限
    sarif = render.build_sarif(repo, con, "test")
    con.close()
    run = sarif["runs"][0]
    assert len(run["results"]) == cap
    props = run["properties"]
    assert props["findings_total"] == total and props["results_cap"] == cap


def test_timeline_ir_follows_verdict_at_order(tmp_path):
    """R-C F-3：时间线事件按 load_verdicts 顺序（verdict_at 升序），与 docstring 一致。"""
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _mk_verdict(repo, "tx-3", verdict_at="2026-11-04T11:00:00+00:00")
    _mk_verdict(repo, "tx-1", verdict_at="2026-11-04T09:00:00+00:00")
    _mk_verdict(repo, "tx-2", verdict_at="2026-11-04T10:00:00+00:00")
    verdicts = s6_transact.load_verdicts(repo)
    ir = render.build_timeline_ir(verdicts)
    assert [e["id"] for e in ir["events"]] == ["tx-1", "tx-2", "tx-3"]


def test_timeline_ir_skips_unreadable_placeholders(tmp_path):
    """R-O：损坏 verdict 文件的 unreadable 占位（verdict_at=""）不进时间线。

    at 空串违反 archify timeline schema 的 ISO 8601 pattern（必须带 Z 或
    ±HH:MM 偏移），一个半写/损坏 verdict 文件曾使整段 timeline validate
    失败、html/timeline.html 降级消失（timeline 无 mermaid 兜底）；机制
    不变量：timeline 事件必须是时间事实，损坏占位不是。诚实面不动：
    load_verdicts 清单仍完整含 unreadable 条目。
    """
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _mk_verdict(repo, "tx-1")  # 默认 needs_confirmation + 有效 verdict_at
    vdir = repo / ".vrp" / "verdicts"
    (vdir / "tx-bad.json").write_text("{not json", encoding="utf-8")  # 半写/损坏
    verdicts = s6_transact.load_verdicts(repo)
    assert [v["status"] for v in verdicts] == ["unreadable", "needs_confirmation"]  # 诚实面完整
    ir = render.build_timeline_ir(verdicts)
    assert [e["id"] for e in ir["events"]] == ["tx-1"]  # 仅时间事实进时间线
    at_re = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,3})?)?(Z|[+-]\d{2}:\d{2})$")
    assert all(at_re.match(e["at"]) for e in ir["events"])  # 全 pattern 合规


def test_timeline_ir_all_unreadable_returns_none(tmp_path):
    """R-O：全部占位无时间戳 → None（空 events 被 archify minItems 拒，不出 timeline）。"""
    repo = _mk_repo(tmp_path)
    _seed(repo)
    vdir = repo / ".vrp" / "verdicts"
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / "tx-bad.json").write_text("{not json", encoding="utf-8")
    verdicts = s6_transact.load_verdicts(repo)
    assert verdicts and verdicts[0]["status"] == "unreadable"  # 前置：确实全是占位
    assert render.build_timeline_ir(verdicts) is None


def test_timeline_ir_sanitizes_event_ids(tmp_path):
    """R-P：事件 id 必须过 _arch_id 清洗——common $defs/id 约束
    ^[a-zA-Z][a-zA-Z0-9_-]*$（字母开头纯 ASCII），verdict tid 却是任意
    字符串（MCP 层 TID_SAFE 只清洗文件名不变形 id 字段）；原始 tid 直出
    曾使 archify validate 拒、html/timeline.html 整段降级消失（与 R-O at
    字段同链换字段复发）。title 保留原始 tid 供人类辨认（诚实面）。
    """
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _mk_verdict(repo, "2026-cleanup", verdict_at="2026-11-04T09:00:00+00:00")
    _mk_verdict(repo, "v1.2 fix", verdict_at="2026-11-04T10:00:00+00:00")
    _mk_verdict(repo, "修复-01", verdict_at="2026-11-04T11:00:00+00:00")
    verdicts = s6_transact.load_verdicts(repo)
    ir = render.build_timeline_ir(verdicts)
    id_re = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]*$")
    assert [e["id"] for e in ir["events"]] == ["n2026-cleanup", "v1-2-fix", "n---01"]
    assert all(id_re.match(e["id"]) for e in ir["events"])  # 全 pattern 合规
    titles = " | ".join(e["title"] for e in ir["events"])
    for raw in ("2026-cleanup", "v1.2 fix", "修复-01"):
        assert raw in titles  # 诚实面：原始 tid 人类可辨


# ----------------------------------------------------------------- Mermaid


def test_mermaid_sequence_acts_to_rect(tmp_path):
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = _ro_con(repo)
    ir = render.build_sequence_ir(repo, con, "flow")
    con.close()
    src = render.mermaid_sequence(ir)
    assert src.startswith("sequenceDiagram")
    assert "participant a as a" in src
    assert "rect rgb(235, 235, 245)" in src and "Note over a,b: 幕一" in src
    assert "a->>b:" in src and "b->>c:" in src


def test_mermaid_architecture(tmp_path):
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = _ro_con(repo)
    ir, _ = render.build_architecture_ir(repo, con)
    con.close()
    src = render.mermaid_architecture(ir)
    assert src.startswith("graph TD")
    assert "m1" in src and "m2" in src
    assert 'm1 -->|"1"| m2' in src  # 跨模块实测边计数（fid-b->fid-c；同模块 a->b 不计）


# ----------------------------------------------------------------- report


def test_render_report_degraded_no_archify(tmp_path, monkeypatch):
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _mk_verdict(repo)
    result = render.render_report(repo)
    out = repo / ".vrp" / "report"
    assert result["archify"] is False
    assert any("archify not found" in r for r in result["degraded"])
    assert (out / "report.html").is_file()
    assert (out / "findings.sarif").is_file()
    assert (out / "ir" / "architecture.json").is_file()
    assert (out / "architecture.mmd").is_file()
    assert not (out / "html").exists() or not any((out / "html").iterdir())
    report = (out / "report.html").read_text(encoding="utf-8")
    assert "facts.git_head" in report
    assert "tx-1" in report  # verdict 清单进报告
    assert "needs_confirmation" in report


# ------------------------------------- #224 报告家族整合（tour 同批产出互链）


def test_render_report_emits_tour_html(tmp_path, monkeypatch):
    """tour 同批产出互链：structure 在 → tour.html 落盘+report.html 模块节
    互链+artifacts 记档；字节与 `vrp tour --html` 独立产出一致（同源纯函数）。"""
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    result = render.render_report(repo)
    out = repo / ".vrp" / "report"
    assert (out / "tour.html").is_file()
    assert "tour.html" in result["artifacts"]
    assert not any("code tour skipped" in r for r in result["degraded"])
    report = (out / "report.html").read_text(encoding="utf-8")
    assert '<a href="tour.html">tour.html</a>' in report
    standalone = tour.render_html(tour.run_tour(repo))
    assert (out / "tour.html").read_text(encoding="utf-8") == standalone


def test_render_report_tour_skipped_no_structure(tmp_path, monkeypatch):
    """structure 缺失诚实跳过：无 tour.html、无互链、degraded 注记记档
    （不阻塞 rc=0——#215 同诚实面）；上轮残留 tour.html 被清（R6' 病根四
    同守：孤儿产物不混入本轮快照）。"""
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("DELETE FROM structure")
    con.commit()
    con.close()
    out = repo / ".vrp" / "report"
    out.mkdir(parents=True, exist_ok=True)
    (out / "tour.html").write_text("stale from previous run", encoding="utf-8")
    result = render.render_report(repo)
    assert not (out / "tour.html").exists()
    assert any("code tour skipped" in r for r in result["degraded"])
    report = (out / "report.html").read_text(encoding="utf-8")
    assert 'href="tour.html"' not in report


# ------------------------------------------- Bottom line（#222 结论先行）


def test_bottom_line_counts_top_pathology_and_actions(tmp_path, monkeypatch):
    """底线节端到端：计数/top 病理/verdict 分解/行动项 + 结论先行位序。"""
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)  # 1 件 P1
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO findings (pathology, kind, source, file_path, start_line, payload_json)"
        " VALUES ('P1', 'k', 's2-astgrep', 'pkg/y.py', 1, '{}')"
    )
    con.execute(
        "INSERT INTO findings (pathology, kind, source, file_path, start_line, payload_json)"
        " VALUES ('P9', 'k', 'etl', 'pkg/z.py', 1, '{}')"
    )
    con.commit()
    con.close()
    _mk_verdict(repo, "tx-1", status="needs_confirmation")
    _mk_verdict(repo, "tx-2", status="committed")
    res = render.render_report(repo)
    html_text = Path(res["report"]).read_text(encoding="utf-8")
    assert "3 finding(s) across 2 pathology type(s)" in html_text
    assert "most frequent: P1 (2).</b>" in html_text
    assert ("2 refactor verdict(s): 1 committed, 1 open "
            "(1 awaiting your confirmation).") in html_text
    assert 'href="#verdict-list-t4-pending-first"' in html_text
    # 结论先行：Bottom line 节在引导节之前
    assert html_text.index("Bottom line") < html_text.index("How to read this report")


def test_bottom_line_clean_state(tmp_path, monkeypatch):
    """空态诚实：无 findings/verdicts 不编造；降级注记（archify 缺失）进行动项。"""
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    res = render.render_report(repo)
    html_text = Path(res["report"]).read_text(encoding="utf-8")
    assert "No findings recorded." in html_text
    assert "rendering note(s) recorded" in html_text  # archify 缺失等降级注记行动项
    assert 'href="#deep-data-for-ai-agents-auditing"' in html_text
    # "无事可做"分支：零行动项时显式表达（单元面——archify 在场才有）
    section = render._bottom_line_section(0, [], [], [])
    assert "Nothing needs your attention right now." in section["body"]


def test_bottom_line_all_committed_verdicts(tmp_path, monkeypatch):
    """全 committed verdicts：all committed 措辞，不出确认行动项。"""
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _mk_verdict(repo, "tx-1", status="committed")
    res = render.render_report(repo)
    html_text = Path(res["report"]).read_text(encoding="utf-8")
    assert "1 refactor verdict(s), all committed." in html_text
    assert "awaiting your confirmation - see" not in html_text


def test_bottom_line_unlisted_pathology_honest():
    """单元面：未知 P 码（不在 PATHOLOGY_LEGEND）诚实标注，不 KeyError。"""
    section = render._bottom_line_section(
        2, [{"pathology": "P777", "c": 2}], [], [])
    assert "<b>P777</b>" in section["body"]
    assert "(code not in legend)" in section["body"]
    assert section["title"] == "Bottom line"


def test_report_section_anchor_slugs(tmp_path, monkeypatch):
    """节标题稳定锚点：slug 折叠确定性（#bottom-line/#pathology-checkup 等）。"""
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    res = render.render_report(repo)
    html_text = Path(res["report"]).read_text(encoding="utf-8")
    assert '<h2 id="bottom-line">' in html_text
    assert '<h2 id="how-to-read-this-report">' in html_text
    assert '<h2 id="pathology-checkup">' in html_text
    assert '<h2 id="verdict-list-t4-pending-first">' in html_text


def test_render_report_reproducible_no_timestamp(tmp_path, monkeypatch):
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _mk_verdict(repo)
    r1 = render.render_report(repo)
    report1 = Path(r1["report"]).read_bytes()
    r2 = render.render_report(repo)
    report2 = Path(r2["report"]).read_bytes()
    assert report1 == report2  # 同 facts.db 字节级同报告（无时间戳）
    assert r1["ir_sha256"] == r2["ir_sha256"]


def test_render_report_artifacts_lf_newlines(tmp_path, monkeypatch):
    """R-Z：报告成品统一 LF（newline pin 行为面）——Windows 裸 text 写会渗 CRLF。

    扫描面含 ir/*.json + findings.sarif + *.mmd + report.html + 模块/符号页
    （_seed_files 使 render_chain 页面写站进执行面；源码片段经 read_text
    通用换行归一后以 LF 落盘）。
    """
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _seed_files(repo)
    _mk_verdict(repo)
    result = render.render_report(repo)
    out = Path(result["report"]).parent
    assert (out / "findings.sarif").is_file()
    assert (out / "ir" / "architecture.json").is_file()
    assert (out / "modules").is_dir()
    offenders = [
        str(p.relative_to(out))
        for p in sorted(out.rglob("*"))
        if p.is_file() and b"\r\n" in p.read_bytes()
    ]
    assert not offenders, f"report artifacts contain CRLF: {offenders}"


def test_render_report_git_head_missing_graceful(tmp_path, monkeypatch):
    """render 只读无 M4（决策点 tx_run 自有 M4 兜底）：meta 空不崩，git_head=''。"""
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("DELETE FROM meta")
    con.commit()
    con.close()
    result = render.render_report(repo)
    report = Path(result["report"]).read_text(encoding="utf-8")
    assert "(none)" in report  # git_head 缺失显式标注，不崩


def test_render_report_skips_corrupt_slice_payload(tmp_path, monkeypatch):
    """R-C F-1：坏 payload_json 的 active slice 被跳过（SystemExit 语义），不崩整报告。"""
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, payload_json, status)"
        " VALUES ('zz-bad', 'bad', 's', 'NOT-JSON', 'active')"
    )
    con.commit()
    con.close()
    result = render.render_report(repo)  # 修复前此处抛 json.JSONDecodeError
    out = repo / ".vrp" / "report"
    assert (out / "report.html").is_file()
    assert (out / "slice-flow.mmd").is_file()  # 好 slice 正常渲染
    assert not (out / "slice-zz-bad.mmd").exists()  # 坏 slice 跳过
    assert result["counts"]["slices"] == 1  # 只有好 slice 计数


def test_build_chain_missing_structure_table(tmp_path):
    """R-C F-4：pre-R2' 旧库无 structure 表——build_chain 诚实降级，不裸抛 OperationalError。"""
    if shutil.which("node") is None:
        pytest.skip("node not in PATH")
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("DROP TABLE structure")
    con.commit()
    con.close()
    res = render_chain.build_chain(repo, tmp_path / "chain", tmp_path / "no.mjs")
    assert res["ok"] is False
    assert any("structure" in n for n in res["notes"])


def test_render_report_real_archify(tmp_path):
    """有 archify 沙箱时全链：validate+render 出 html（E2E，浅 fixture）。"""
    mjs = render.find_archify_mjs()
    if mjs is None:
        pytest.skip("archify sandbox not available")
    if shutil.which("node") is None:
        pytest.skip("node not available")
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _mk_verdict(repo)
    result = render.render_report(repo)
    assert result["archify"] is True
    assert result["degraded"] == []
    out = repo / ".vrp" / "report"
    assert (out / "html" / "architecture.html").is_file()
    assert (out / "html" / "slice-flow.html").is_file()
    assert (out / "html" / "timeline.html").is_file()
    # R7'(2)：模块交互图链成功 → chain/ 出、L1/L2 不出
    assert result["chain"]["ok"] is True
    assert result["counts"]["chain_modules"] == 2
    assert result["counts"]["chain_pages"] == 8  # index + arch 总览 + 2 树页 + 2 网格 + 1 代码页 + 1 业务线专页
    assert (out / "chain" / "index.html").is_file()
    assert not (out / "modules").exists()
    assert not (out / "symbols").exists()
    assert (out / "ir" / "chain-index.json").is_file()
    assert not (out / "ir" / "modules-index.json").exists()
    # R6' 产物完整性不变量：渲出的每个 html 必被 report.html 链接（无孤儿）
    report_text = (out / "report.html").read_text(encoding="utf-8")
    for html_file in (out / "html").glob("*.html"):
        assert f"html/{html_file.name}" in report_text, f"孤儿 html：{html_file.name}"
    assert 'href="chain/index.html"' in report_text  # L0 → 链入口


# ------------------------------------------- R6'：staleness 横幅 + 输出清理


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )


def _mk_git_repo(base: Path) -> Path:
    repo = _mk_repo(base)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    (repo / "x.txt").write_text("1", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c1")
    return repo


def _set_git_head(repo: Path, head: str) -> None:
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("UPDATE meta SET value = ? WHERE key = 'git_head'", (head,))
    con.commit()
    con.close()


def _head(repo: Path) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    )
    return proc.stdout.strip()


def test_staleness_none_when_fresh_or_nongit(tmp_path):
    repo = _mk_git_repo(tmp_path)
    assert render._staleness(repo, _head(repo)) is None
    assert render._staleness(repo, "") is None  # 无 git_head 不判定
    nongit = _mk_repo(tmp_path / "sub")
    assert render._staleness(nongit, "0" * 40) is None


def test_staleness_detected_when_behind(tmp_path):
    repo = _mk_git_repo(tmp_path)
    old = _head(repo)
    (repo / "x.txt").write_text("2", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "c2")
    st = render._staleness(repo, old)
    assert st is not None
    assert st["behind"] == 1 and st["head"] == _head(repo) and st["facts_head"] == old


def test_staleness_git_calls_go_through_run_tree(tmp_path, monkeypatch):
    """R-L/R-AP：_staleness 两条 git 调用收编 procs.run_tree（timeout=15）。
    编码纪律（utf-8+replace）随收编归 run_tree 统一层——test_procs 的
    test_run_tree_decodes_invalid_utf8_with_replace 已钉。"""
    repo = _mk_git_repo(tmp_path)
    captured: list[dict] = []

    def fake_tree(cmd, cwd=None, timeout=None, env=None):
        captured.append({"cmd": list(cmd), "timeout": timeout})
        out = _head(repo) if "rev-parse" in cmd else "3"
        return {"returncode": 0, "timed_out": False, "stdout": out, "stderr": ""}

    monkeypatch.setattr(render.procs, "run_tree", fake_tree)
    st = render._staleness(repo, "0" * 40)
    assert st is not None  # "0"*40 != HEAD → 两条 git 调用都触发
    assert st["behind"] == 3
    assert len(captured) == 2
    assert all(c["timeout"] == 15 for c in captured)


def test_staleness_timeout_returns_none(tmp_path, monkeypatch):
    """R-AP：_staleness 超时面（run_tree timed_out）按契约降级 None。"""
    repo = _mk_git_repo(tmp_path)

    def fake_tree(cmd, cwd=None, timeout=None, env=None):
        return {"returncode": -1, "timed_out": True, "stdout": "", "stderr": ""}

    monkeypatch.setattr(render.procs, "run_tree", fake_tree)
    assert render._staleness(repo, "0" * 40) is None


def test_report_carries_stale_banner(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_git_repo(tmp_path)
    _seed(repo)
    _set_git_head(repo, _head(repo))
    (repo / "x.txt").write_text("2", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "c2")
    result = render.render_report(repo)
    text = Path(result["report"]).read_text(encoding="utf-8")
    assert "Stale report" in text
    assert "about 1 commit(s) behind current HEAD" in text


def test_report_no_banner_when_fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_git_repo(tmp_path)
    _seed(repo)
    _set_git_head(repo, _head(repo))
    result = render.render_report(repo)
    text = Path(result["report"]).read_text(encoding="utf-8")
    assert "Stale report" not in text


def test_render_report_cleans_orphans_keeps_external(tmp_path, monkeypatch):
    """R6' 病根四：渲染前清自有产物——上轮孤儿（timeline 孤儿教训）不得混入本轮。"""
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    out = repo / ".vrp" / "report"
    (out / "html").mkdir(parents=True)
    (out / "ir").mkdir(parents=True)
    (out / "html" / "timeline.html").write_text("orphan", encoding="utf-8")
    (out / "ir" / "timeline.json").write_text("{}", encoding="utf-8")
    (out / "slice-dead.mmd").write_text("orphan", encoding="utf-8")
    (out / "old-report.html").write_text("x", encoding="utf-8")
    (out / "keep.txt").write_text("external", encoding="utf-8")
    render.render_report(repo)
    assert not (out / "html" / "timeline.html").exists()
    assert not (out / "ir" / "timeline.json").exists()
    assert not (out / "slice-dead.mmd").exists()
    assert (out / "old-report.html").exists()  # 非 render 自有名（只写 report.html），不动
    assert (out / "keep.txt").exists()  # 外部文件不动
    assert (out / "architecture.mmd").is_file()
    assert (out / "report.html").is_file()


# ------------------------------------------------------- 快材料（MCP）


def test_render_slice_material(tmp_path):
    repo = _mk_repo(tmp_path)
    _seed(repo)
    material = render.render_slice(repo, "flow")
    assert material["slice_id"] == "flow"
    assert material["participants"] == 3 and material["messages"] == 2 and material["acts"] == 1
    assert material["mermaid"].startswith("sequenceDiagram")


def test_render_verdicts_material(tmp_path):
    repo = _mk_repo(tmp_path)
    _mk_verdict(repo, "tx-1", "needs_confirmation")
    _mk_verdict(repo, "tx-2", "committed")
    material = render.render_verdicts(repo)
    assert material["count"] == 2
    assert [o["tid"] for o in material["open"]] == ["tx-1"]
    assert [t["tid"] for t in material["t4_pending"]] == ["tx-1"]


# ----------------------------------------------------------------- CLI


def test_cli_report_wiring(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    from vrp import cli

    repo = _mk_repo(tmp_path)
    _seed(repo)
    rc = cli.main(["report", str(repo), "--json"])
    assert rc == 0
    assert (repo / ".vrp" / "report" / "report.html").is_file()
    assert "S8 report" in capsys.readouterr().out


def test_cli_report_out_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    from vrp import cli

    repo = _mk_repo(tmp_path)
    _seed(repo)
    out = tmp_path / "reports"
    rc = cli.main(["report", str(repo), "--out", str(out)])
    assert rc == 0
    assert (out / "report.html").is_file()


# ------------------------------------------- R7'：L1 模块页 / L2 符号页（多级下钻）


def _seed_files(repo: Path) -> None:
    (repo / "pkg").mkdir(exist_ok=True)
    (repo / "pkg" / "x.py").write_text(
        "def a():\n    return 1\n\n\ndef b():\n    return 2\n\n\ndef c():\n    return 3\n",
        encoding="utf-8",
    )


def test_module_and_symbol_pages_chain(tmp_path, monkeypatch):
    """主链优先：L0 report → L1 modules → L2 symbols（含源码片段）互链贯通。"""
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _seed_files(repo)
    result = render.render_report(repo)
    out = repo / ".vrp" / "report"
    assert result["counts"]["module_pages"] == 2
    assert result["counts"]["symbol_pages"] == 3
    assert (out / "modules" / "m0-m1.html").is_file()
    assert (out / "modules" / "m1-m2.html").is_file()
    for fid in ("fid-a", "fid-b", "fid-c"):
        assert (out / "symbols" / f"{fid}.html").is_file()
    report = (out / "report.html").read_text(encoding="utf-8")
    assert 'href="modules/m0-m1.html"' in report  # L0 → L1
    assert 'href="modules/m1-m2.html"' in report
    mod = (out / "modules" / "m0-m1.html").read_text(encoding="utf-8")
    assert 'href="../report.html"' in mod  # L1 → L0
    assert 'href="../symbols/fid-b.html"' in mod  # L1 → L2
    sym = (out / "symbols" / "fid-a.html").read_text(encoding="utf-8")
    assert 'href="../report.html"' in sym  # L2 → L0
    assert 'href="../modules/m0-m1.html"' in sym  # L2 → L1
    assert "def a():" in sym  # 源码片段（真实文件）
    assert "flow" in sym  # 所属业务线
    assert "graph LR" in sym  # 邻域图


def test_interlink_integrity_all_targets_exist(tmp_path, monkeypatch):
    """互链完整性不变量：所有页面上每个 href 目标必须存在（静态多页无断链）。"""
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _seed_files(repo)
    render.render_report(repo)
    out = repo / ".vrp" / "report"
    pages = [out / "report.html"]
    pages += sorted((out / "modules").glob("*.html"))
    pages += sorted((out / "symbols").glob("*.html"))
    assert len(pages) == 6  # 1 report + 2 模块页 + 3 符号页（确定性）
    for page in pages:
        text = page.read_text(encoding="utf-8")
        for target in re.findall(r'href="([^"]+)"', text):
            if target.startswith(("http://", "https://")):
                continue
            if target.startswith("#"):  # 页内锚点：必须命中本页实存 id（#222）
                assert f'id="{target[1:]}"' in text, f"{page.name}: 断锚 {target}"
                continue
            assert (page.parent / target).exists(), f"{page.name}: 断链 {target}"


def test_module_page_dir_fallback(tmp_path, monkeypatch):
    """structure rejected → 目录聚合兜底出模块页（与 L0 IR 同源语义）。"""
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("UPDATE structure SET status = 'rejected'")
    con.commit()
    con.close()
    result = render.render_report(repo)
    out = repo / ".vrp" / "report"
    assert result["counts"]["module_pages"] == 1  # 目录 pkg 聚合
    page = out / "modules" / "m0-pkg.html"
    assert page.is_file()
    assert "directory fallback" in page.read_text(encoding="utf-8")


def test_symbol_pages_global_cap_honest(tmp_path, monkeypatch):
    """符号页全局 cap：截断须诚实标注，不出页的符号不落文件。"""
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    monkeypatch.setattr(render, "SYMBOL_PAGES_GLOBAL_CAP", 1)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    result = render.render_report(repo)
    out = repo / ".vrp" / "report"
    assert result["counts"]["symbol_pages"] == 1
    assert (out / "symbols" / "fid-a.html").is_file()  # m1 候选字典序首个
    assert not (out / "symbols" / "fid-b.html").exists()
    report = (out / "report.html").read_text(encoding="utf-8")
    assert "truncated" in report  # 诚实标注
    idx = json.loads((out / "ir" / "modules-index.json").read_text(encoding="utf-8"))
    assert idx["symbol_pages"] == ["fid-a"] and idx["symbol_pages_truncated"] is True


def test_code_snippet_variants(tmp_path):
    repo = tmp_path / "r"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "x.py").write_text("l1\nl2\nl3\nl4\nl5\nl6\nl7\n", encoding="utf-8")
    sn = render._code_snippet(repo, "pkg/x.py", 4, 4)
    assert sn is not None and sn["lo"] == 1 and sn["hi"] == 7 and not sn["truncated"]  # ±3 上下文
    assert sn["text"].splitlines()[0] == "l1"
    sn2 = render._code_snippet(repo, "pkg/x.py", 1, 1)
    assert sn2 is not None and sn2["lo"] == 1 and sn2["hi"] == 4 and not sn2["truncated"]
    short = tmp_path / "s"
    short.mkdir()
    (short / "f.py").write_text("only\n", encoding="utf-8")
    sn3 = render._code_snippet(short, "f.py", 1, 1)
    assert sn3 is not None and sn3["truncated"]  # EOF 截断（want_hi=4 > 1 行）
    assert render._code_snippet(repo, "missing.py", 1, 1) is None  # 文件缺失
    assert render._code_snippet(repo, "<synthetic>", 1, 1) is None  # 尖括号 synthetic 守卫
    assert render._code_snippet(repo, "../escape.py", 1, 1) is None  # .. 逃逸守卫
    assert render._code_snippet(repo, "C:/abs.py", 1, 1) is None  # 绝对路径守卫


def test_module_page_pathology_badges_and_findings(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute("UPDATE findings SET anchor_fid = 'fid-a'")
    con.commit()
    con.close()
    render.render_report(repo)
    out = repo / ".vrp" / "report"
    mod = (out / "modules" / "m0-m1.html").read_text(encoding="utf-8")
    assert ">P1<" in mod  # 符号行病理徽章
    assert "pkg/x.py:2" in mod  # findings 表（按文件命中）
    sym = (out / "symbols" / "fid-a.html").read_text(encoding="utf-8")
    assert ">P1<" in sym
    assert "class s0 p1" in sym  # 邻域图焦点病理着色
    assert "class s1 p1" in mod  # 模块图成员病理着色（fid-a=s1）


def test_mermaid_module_graph(tmp_path):
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = _ro_con(repo)
    md = render._module_page_data(con, 0, render._iter_modules(con)[0])
    con.close()
    src = render.mermaid_module_graph(md)
    assert src.startswith("graph LR")
    assert "classDef p1 fill:#fdf0f0,stroke:#b3261e" in src  # 病理着色样式恒备
    assert 's0["b"]' in src and 's1["a"]' in src  # 度序：b(2) > a(1)
    assert "s1 --> s0" in src  # a→b 实测边


def test_multilevel_pages_reproducible(tmp_path, monkeypatch):
    """复现契约扩展到 L1/L2：两次渲染全产物字节级全等（无时间戳/确定性排序）。"""
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _seed_files(repo)
    r1 = render.render_report(repo)
    out = repo / ".vrp" / "report"

    def _snapshot(root: Path) -> dict:
        return {
            str(p.relative_to(root)).replace("\\", "/"): p.read_bytes()
            for p in sorted(root.rglob("*"))
            if p.is_file() and p.suffix in (".html", ".json", ".mmd", ".sarif")
        }

    snap1 = _snapshot(out)
    r2 = render.render_report(repo)
    snap2 = _snapshot(out)
    assert r1["ir_sha256"] == r2["ir_sha256"]
    assert len(snap1) >= 10  # report + 2 模块页 + 3 符号页 + ir 若干 + sarif + mmd
    assert snap1 == snap2


# ------------------------------------- R7'(2)：模块交互图链（archify 三段式）


def _need_archify():
    if render.find_archify_mjs() is None:
        pytest.skip("archify not available")
    if shutil.which("node") is None:
        pytest.skip("node not available")


def test_chain_happy_path(tmp_path):
    """链成功：chain/ 出、L1/L2 不出、report 链接贯通、chain-index 进 ir。"""
    _need_archify()
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _seed_files(repo)
    result = render.render_report(repo)
    out = repo / ".vrp" / "report"
    assert result["chain"]["ok"] is True
    assert result["degraded"] == []
    assert result["counts"]["chain_modules"] == 2  # m1 + m2
    assert result["counts"]["module_pages"] == 0  # L1 不出
    assert result["counts"]["symbol_pages"] == 0  # L2 不出
    chain = out / "chain"
    assert (chain / "index.html").is_file()
    assert (chain / "t-m1-overview.html").is_file()  # v8：模块入口 = 文件总览树
    assert (chain / "t-m2-overview.html").is_file()
    assert (chain / "s3-m1-x.html").is_file()  # m1 网格（a、b）
    assert (chain / "s3-m2-x.html").is_file()  # m2 网格（c）
    assert (chain / "s4f-pkg-x.html").is_file()  # 唯一代码页（共享文件单次写）
    assert (chain / "arch.html").is_file()  # v8 反馈轮：全局分层总览
    assert (chain / "sl-flow.html").is_file()  # v8 反馈轮：业务线专页
    arch = (chain / "arch.html").read_text(encoding="utf-8")
    assert 'data-node-id="m0"' in arch and 'data-node-id="m1"' in arch
    assert "t-m1-overview.html" in arch  # 模块节点下钻目标
    assert "domain" in arch and "service" in arch  # 层边界
    sl = (chain / "sl-flow.html").read_text(encoding="utf-8")
    assert 'href="s4f-pkg-x.html?slice=flow#sym-a"' in sl  # 步骤直达代码锚点（带 slice）
    assert "幕一" in sl  # acts 透出
    code = (chain / "s4f-pkg-x.html").read_text(encoding="utf-8")
    assert '<span class="sec">calls</span>' in code  # rel 条：调用/被调（v8 用户反馈）
    assert 'href="#sym-b"' in code  # a→b CALLS：同页锚点 chip
    idx_html = (chain / "index.html").read_text(encoding="utf-8")
    assert 'href="arch.html"' in idx_html  # 分层总览入口
    assert 'class="slchip" href="sl-flow.html"' in idx_html  # 业务线区
    assert 'class="lhead">domain' in idx_html  # 按层分组段落头
    assert not (out / "modules").exists()
    assert not (out / "symbols").exists()
    idx = json.loads((out / "ir" / "chain-index.json").read_text(encoding="utf-8"))
    assert idx["kind"] == "chain-index"
    assert [m["module_id"] for m in idx["modules"]] == ["m1", "m2"]
    assert all(m["entry"].startswith("t-") for m in idx["modules"])  # v8 入口=树页
    assert idx["file_pages"] == ["pkg/x.py"]
    report = (out / "report.html").read_text(encoding="utf-8")
    assert 'href="chain/index.html"' in report  # L0 → 链入口
    assert 'href="chain/s4f-pkg-x.html"' in report  # findings → 文件页


def test_chain_link_integrity(tmp_path):
    """链完整性不变量：href + M（JS 点击图）双源——每个目标文件与锚点必须存在。"""
    _need_archify()
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _seed_files(repo)
    render.render_report(repo)
    chain = repo / ".vrp" / "report" / "chain"
    pages = sorted(chain.glob("*.html"))
    assert [p.name for p in pages] == [
        "arch.html", "index.html", "s3-m1-x.html", "s3-m2-x.html",
        "s4f-pkg-x.html", "sl-flow.html", "t-m1-overview.html",
        "t-m2-overview.html",
    ]
    texts = {p.name: p.read_text(encoding="utf-8") for p in pages}
    # 代码页含全部符号锚点（全局索引：m1 的 a/b + m2 的 c 共存一页）
    for anchor in ("sym-a", "sym-b", "sym-c"):
        assert f'id="{anchor}"' in texts["s4f-pkg-x.html"], anchor
    ids_by_page = {name: set(re.findall(r'id="([^"]+)"', t)) for name, t in texts.items()}
    for p in pages:
        hrefs = re.findall(r'href="([^"]+)"', texts[p.name])
        m = re.search(r"var M=(\{.*?\});var PG", texts[p.name], re.S)
        if m:  # 注入的点击图（href 之外的第二链接源）
            hrefs += list(json.loads(m.group(1)).values())
        assert hrefs, f"{p.name}: 无链接可验"
        for h in hrefs:
            if h.startswith(("http://", "https://", "mailto:", "?", "#")):
                continue  # 外链 / 纯 query（v8 业务线 chips）/ 纯锚点
                # mailto: archify v3.3.4 起自动 linkify 文本中的邮箱（外链非链内页）
            file_part, _, frag = h.partition("#")
            file_part = file_part.split("?", 1)[0]  # 剥 query（?from=/?slice=）
            target = p.parent / file_part if file_part else p
            assert target.exists(), f"{p.name}: 断链 {h}"
            if frag:
                assert frag in ids_by_page[target.name], f"{p.name}: 缺锚点 {h}"


def test_build_arch_ir_layers_and_slice_projection():
    """全局分层总览 IR（v8 反馈轮）：层=边界、模块=pos 节点、跨模块连线计数、
    业务线投影到模块节点（slice 高亮在全局架构可见）。"""
    layers = [{"name": "core"}, {"name": "interface"}]
    mod_entries = [
        {"module_id": "pipeline", "entry": "t-pipeline-overview.html",
         "layer": "core", "responsibility": "S0-S5 编排与执行"},
        {"module_id": "cli", "entry": "t-cli-overview.html",
         "layer": "interface", "responsibility": "命令行入口"},
        {"module_id": "orphan", "entry": "t-orphan-overview.html",
         "layer": "", "responsibility": "未知层"},
    ]
    slices = {"flow": {"name": "线", "fids": ["f1", "f2", "f3"]}}
    ir, clicks, sn, chips, dropped = render_chain.build_arch_ir(
        mod_entries, layers, {("cli", "pipeline"): 3}, slices,
        {"f1": "pipeline", "f2": "cli", "f3": "nowhere"})
    assert ir["diagram_type"] == "architecture"
    assert [b["label"] for b in ir["boundaries"]] == ["core", "interface", "other"]
    assert set(clicks.values()) == {"t-pipeline-overview.html",
                                    "t-cli-overview.html",
                                    "t-orphan-overview.html"}
    assert len(clicks) == 3  # nid 去重（m0/m1/m2）
    assert ir["connections"] == [{"id": "e0", "from": "m1", "to": "m0"}]  # cli→pipeline，无 label（防重叠）
    assert sn == {"flow": ["m0", "m1"]}  # 链外 fid（f3）不投影
    assert chips == [{"sid": "flow", "name": "线", "applicable": True}]
    for c in ir["components"]:
        assert c["pos"] and c["size"]  # 渲染必需


def test_chain_dataflow_fid_clicks_direction(tmp_path):
    """S1 dataflow 节点下钻方向：M 键 = IR 节点 id（nid），值 = 文件页锚点。

    回归锁定（fa6213f 起存量 bug）：fid_clicks 若按 {fid: nid} 存，
    build_chain 消费按 {nid: fid} 解包得 clicks 空 → s1 页 JS 不注入、
    节点不可点；且链链接完整性测试对 M 缺失静默跳过（if m:），不设
    本测试则方向反转无红灯。
    """
    _need_archify()
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    for fid, name, fpath, start in (
            ("fid-a", "a", "pkg/x.py", 1), ("fid-c", "c", "pkg/y.py", 1)):
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
            " VALUES (?, 'p', ?, 'Function', ?, ?, ?, ?, 'h')",
            (fid, f"pkg.{name}", name, fpath, start, start + 2),
        )
    con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES ('fid-a', 'fid-c', 'CALLS', 'structural')")
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({
            "modules": [{"module_id": "m1", "name": "甲", "responsibility": "负责一",
                          "symbol_fids": ["fid-a", "fid-c"], "layer": "domain"}],
            "layers": [{"name": "domain", "may_depend_on": []}],
        }),),
    )
    con.commit()
    con.close()
    (repo / "pkg").mkdir()
    (repo / "pkg" / "x.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (repo / "pkg" / "y.py").write_text("def c():\n    return 3\n", encoding="utf-8")
    render.render_report(repo)
    chain = repo / ".vrp" / "report" / "chain"
    page = chain / "s1-m1-dataflow.html"
    assert page.is_file()  # 2 文件真实符号 → s1 dataflow 入口
    text = page.read_text(encoding="utf-8")
    m = re.search(r"var M=(\{.*?\});var PG", text, re.S)
    assert m, "s1 dataflow 页缺节点点击 JS（fid_clicks 方向反转回归）"
    clicks = json.loads(m.group(1))
    ir = json.loads((chain / "ir" / "s1-m1-dataflow.json").read_text(encoding="utf-8"))
    node_ids = {n["id"] for n in ir["nodes"]}
    assert clicks, "M 为空：节点下钻全部丢失"
    assert set(clicks) <= node_ids, f"M 键须为 IR 节点 id 而非 fid: {sorted(clicks)}"
    for href in clicks.values():
        file_part, _, frag = href.partition("#")
        target = chain / file_part
        assert target.is_file(), f"断链 {href}"
        assert f'id="{frag}"' in target.read_text(encoding="utf-8"), f"缺锚点 {href}"


def test_chain_code_page_full_symbols_and_calls(tmp_path):
    """代码页全量符号 + 调用/被调（v8 用户反馈回归锁）。

    curated symbol_fids 给文件只分代表符号时（本仓实测 s0_precheck.py 只
    分到 1 个非 File 符号），代码页仍须：锚点/大纲/rel 条覆盖整文件 DB
    符号（含非 curated）；每符号调用/被调 chips；链外调用方（无页可下
    钻）灰显命名，title 带 @file。
    """
    _need_archify()
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    # pkg/x.py：a/b curated；d 同文件非 curated；e 链外文件（调用方）
    for fid, name, fpath, start in (
            ("fid-a", "a", "pkg/x.py", 1), ("fid-b", "b", "pkg/x.py", 5),
            ("fid-d", "d", "pkg/x.py", 9), ("fid-e", "e", "pkg/caller.py", 1)):
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
            " VALUES (?, 'p', ?, 'Function', ?, ?, ?, ?, 'h')",
            (fid, f"pkg.{name}", name, fpath, start, start + 2),
        )
    con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES ('fid-a', 'fid-b', 'CALLS', 'structural')")
    con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES ('fid-b', 'fid-d', 'CALLS', 'structural')")
    con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES ('fid-e', 'fid-a', 'CALLS', 'structural')")
    # 内置桩（<python-builtins>）：CALLS 边存在但 rel 条不展示（纯噪音）
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('fid-bi', 'p', 'pkg.len', 'Function', 'len', '<python-builtins>', 1, 1, 'h')"
    )
    con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES ('fid-b', 'fid-bi', 'CALLS', 'structural')")
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({
            "modules": [{"module_id": "m1", "name": "甲", "responsibility": "负责一",
                          "symbol_fids": ["fid-a", "fid-b"], "layer": "domain"}],
            "layers": [{"name": "domain", "may_depend_on": []}],
        }),),
    )
    con.commit()
    con.close()
    (repo / "pkg").mkdir()
    (repo / "pkg" / "x.py").write_text(
        "def a():\n    return 1\n\n\ndef b():\n    return 2\n\n\ndef d():\n    return 4\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "caller.py").write_text("def e():\n    return 5\n", encoding="utf-8")
    render.render_report(repo)
    chain = repo / ".vrp" / "report" / "chain"
    page = (chain / "s4f-pkg-x.html").read_text(encoding="utf-8")
    assert 'id="sym-d"' in page  # 非 curated 符号也有锚点（整文件覆盖）
    assert ">d</a>" in page  # 大纲含 d
    assert 'href="#sym-b"' in page  # a 调 b：同页锚点 chip
    assert 'href="#sym-d"' in page  # b 调 d：全量覆盖后可链接
    assert '<span class="sec">called by</span>' in page
    # 链外调用方 e：灰显命名（无 href），title 带 @file
    assert '<span class="chip dim" title="e @ pkg/caller.py">e</span>' in page
    # 内置桩不进 rel 条（<python-builtins> 合成路径过滤）
    assert ">len</span>" not in page
    assert "python-builtins" not in page
    # 网格/树（v8 用户反馈二轮）：文件符号浏览器用整文件全量——非 curated
    # 的 d 进网格（节点 + 点击直达代码锚点）；总览树计数与代码页口径一致
    grid = (chain / "s3-m1-x.html").read_text(encoding="utf-8")
    assert 'data-node-label="d"' in grid  # 非 curated 符号 d 有网格节点
    assert "#sym-d" in grid  # 网格节点 → 代码页锚点（全量覆盖后可点击）
    tree = (chain / "t-m1-overview.html").read_text(encoding="utf-8")
    assert "3 symbols" in tree  # 全量计数（a/b/d），非 curated 的 2
    assert "2 symbols" not in tree


def test_chain_no_archify(tmp_path, monkeypatch):
    """无 archify：不出 chain/，counts 归零，L1/L2 兜底不受影响。"""
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    result = render.render_report(repo)
    out = repo / ".vrp" / "report"
    assert result["chain"]["ok"] is False
    assert result["counts"]["chain_modules"] == 0
    assert not (out / "chain").exists()
    assert result["counts"]["module_pages"] == 2  # L1/L2 照常


def test_chain_fake_mjs_degrades_to_l1(tmp_path, monkeypatch):
    """假 archify（存在但崩）：链失败整体清理 → L1/L2 兜底 + 降级记录。"""
    fake = tmp_path / "fake.mjs"
    fake.write_text('throw new Error("boom");', encoding="utf-8")
    monkeypatch.setenv("VRP_ARCHIFY_MJS", str(fake))
    repo = _mk_repo(tmp_path)
    _seed(repo)
    result = render.render_report(repo)
    out = repo / ".vrp" / "report"
    assert result["chain"]["ok"] is False
    assert not (out / "chain").exists()  # 失败链整体清理（无半成品）
    assert result["counts"]["chain_modules"] == 0
    assert result["counts"]["module_pages"] == 2  # L1 兜底
    assert (out / "modules" / "m0-m1.html").is_file()
    assert (out / "ir" / "modules-index.json").is_file()
    assert not (out / "ir" / "chain-index.json").exists()
    assert any("module chain degraded" in d for d in result["degraded"])


def test_chain_path_guard():
    """路径守卫：绝对/含冒号/.. 逃逸/synthetic 尖括号全拒。"""
    assert render_chain._path_ok("pkg/x.py")
    assert render_chain._path_ok("a/b/c.js")
    assert not render_chain._path_ok("")
    assert not render_chain._path_ok("C:/abs.py")  # 绝对 + 冒号
    assert not render_chain._path_ok("/abs.py")
    assert not render_chain._path_ok("../esc.py")  # .. 逃逸
    assert not render_chain._path_ok("a/../../b.py")
    assert not render_chain._path_ok("<synthetic>")  # synthetic 守卫
    assert not render_chain._path_ok("pkg/x:y.py")  # 冒号（Windows 盘符/流语法）


def test_chain_reproducible(tmp_path):
    """复现契约扩展到链：两次渲染全产物（含 chain/ 与 archify 图）字节级全等。"""
    _need_archify()
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _seed_files(repo)

    def _snapshot(root: Path) -> dict:
        return {
            str(p.relative_to(root)).replace("\\", "/"): p.read_bytes()
            for p in sorted(root.rglob("*"))
            if p.is_file() and p.suffix in (".html", ".json", ".mmd", ".sarif")
        }

    r1 = render.render_report(repo)
    out = repo / ".vrp" / "report"
    snap1 = _snapshot(out)
    assert any(k.startswith("chain/") for k in snap1)  # 链产物确实在快照内
    r2 = render.render_report(repo)
    snap2 = _snapshot(out)
    assert r1["ir_sha256"] == r2["ir_sha256"]
    assert snap1 == snap2


def test_report_user_sections(tmp_path, monkeypatch):
    """report.html 用户信息架构：引导/总览/体检/深层数据 + P 码图例 + findings 折叠。

    用户产物定位锁定：AI 梳理产出（模块职责/层规则）必须进用户主视觉，
    深层材料（SARIF/Datasette）归拢折叠节。
    """
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _seed_files(repo)
    render.render_report(repo)
    t = (repo / ".vrp" / "report" / "report.html").read_text(encoding="utf-8")
    assert "How to read this report" in t
    assert "Project overview" in t
    assert "Responsibility (AI-curated)" in t
    assert "负责一" in t and "负责二" in t  # AI 梳理职责透传（数据原样）
    assert "Layer rules" in t
    assert "Pathology checkup" in t
    assert "debug residue" in t  # P 码图例人话
    assert "Full findings index - click to expand" in t  # 裸清单降权折叠
    assert "Deep data (for AI agents & auditing)" in t
    assert "findings.sarif" in t  # SARIF 归入深层数据节
    assert "datasette .vrp/facts.db" in t
    # 体检节：_seed 的 P1 finding 计入（人话标题 + 来源）
    assert "P1 - debug residue" in t
    assert "s2-astgrep" in t


def test_chain_index_cards_show_curation(tmp_path):
    """index 卡片呈现 AI 梳理产出：职责一句话 + 层徽标 + 模块依赖 + 层序排序。"""
    _need_archify()
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _seed_files(repo)
    render.render_report(repo)
    chain = repo / ".vrp" / "report" / "chain"
    idx = (chain / "index.html").read_text(encoding="utf-8")
    assert "负责一" in idx and "负责二" in idx  # 卡片职责（AI 梳理）
    assert 'class="lay">domain<' in idx and 'class="lay">service<' in idx
    assert "depends on: m2" in idx  # fid-b→fid-c 跨模块边聚合
    # 层序：domain 层的 m1 卡先于 service 层的 m2 卡
    assert idx.index("<h2>m1</h2>") < idx.index("<h2>m2</h2>")
    irj = json.loads((repo / ".vrp" / "report" / "ir" / "chain-index.json").read_text(encoding="utf-8"))
    m1 = next(m for m in irj["modules"] if m["module_id"] == "m1")
    assert m1["responsibility"] == "负责一"
    assert m1["layer"] == "domain"
    assert m1["depends_on"] == ["m2"]


# ------------------------------------------- archify validate 错误通道（R7' tsa 空括号病根）

def test_archify_error_text_json_stdout():
    """validate --json 失败：错误在 stdout JSON 的 error 字段（stderr 恒空）。"""
    stdout = json.dumps({"ok": False, "error": "sequence schema validation failed:\n  / must have required property 'meta'"})
    got = render._archify_error_text(stdout, "")
    assert "must have required property" in got
    assert got.startswith("sequence schema")


def test_archify_error_text_plain_stderr_fallback():
    got = render._archify_error_text("", "plain failure text")
    assert got == "plain failure text"


def test_archify_error_text_non_json_stdout_passthrough():
    got = render._archify_error_text("not json at all", "ignored")
    assert got == "not json at all"


def test_archify_error_text_limit():
    got = render._archify_error_text("x" * 500, "")
    assert len(got) == 120


def test_archify_error_text_empty_both():
    assert render._archify_error_text("", "") == ""


def test_render_chain_error_text_uses_stdout_json():
    """render_chain._archify_error_text 与 render 同语义（R-AO：随 _render_diagram
    收编 procs.run_tree，入参由 CompletedProcess 改 dict 形状）。"""
    res = {"returncode": 1, "timed_out": False,
           "stdout": json.dumps({"ok": False, "error": "boom detail"}), "stderr": ""}
    assert render_chain._archify_error_text(res) == "boom detail"
    res2 = {"returncode": 1, "timed_out": False, "stdout": "", "stderr": "plain err"}
    assert render_chain._archify_error_text(res2) == "plain err"


def test_archify_error_text_nondict_json_stdout_degrades():
    """AU-10 render 站：stdout 合法 JSON 但非 dict（list/str）——修前 doc.get 裸抛
    AttributeError，逃 render_report 的 (TimeoutExpired, OSError) 捕获崩整报告；
    修后回退原文截断，validate 失败按单件降级。"""
    assert render._archify_error_text("[1, 2]", "") == "[1, 2]"
    assert render._archify_error_text('"boom"', "") == '"boom"'


def test_render_chain_error_text_nondict_json_stdout_degrades():
    """AU-10 chain 站：同族同修——修前非 dict JSON 抛 AttributeError 逃 Pass1
    单图原子性（整链经 except Exception 降级而非单模块弃链）；修后回退原文。"""
    res = {"returncode": 1, "timed_out": False, "stdout": "[1, 2]", "stderr": ""}
    assert render_chain._archify_error_text(res) == "[1, 2]"
    res2 = {"returncode": 1, "timed_out": False, "stdout": '"boom"', "stderr": ""}
    assert render_chain._archify_error_text(res2) == '"boom"'


def test_render_report_archify_nondict_json_error_degrades(tmp_path, monkeypatch):
    """AU-10 集成：archify validate rc≠0 且 stdout 合法 JSON 非 dict——修前双站
    AttributeError（chain 站吞进链降级注记、render 站逃捕获崩整报告）；修后
    双站回退原文，报告照出、降级诚实记录。"""
    fake = tmp_path / "stub.mjs"
    fake.write_text("// stub\n", encoding="utf-8")
    monkeypatch.setenv("VRP_ARCHIFY_MJS", str(fake))
    monkeypatch.setattr(
        procs, "run_tree",
        lambda cmd, timeout=60: {"returncode": 1, "timed_out": False,
                                 "stdout": "[1, 2]", "stderr": ""})
    repo = _mk_repo(tmp_path)
    _seed(repo)
    result = render.render_report(repo)  # 修复前此处抛 AttributeError
    out = Path(result["report"]).parent
    assert (out / "report.html").is_file()
    assert result["chain"]["ok"] is False
    assert any("[1, 2]" in n for n in result["chain"].get("notes", []))
    assert any("archify validate failed" in d and "[1, 2]" in d for d in result["degraded"])


def _mk_slow_archify_mjs(tmp_path: Path) -> Path:
    """node 慢垫片：spawn 孙 python（继承 stdio，90s）+ node 自身存活 90s——
    archify.mjs spawn 子进程的同型形态（vendor 源码 child_process 实锤）；
    睡眠须>杀路径界 50s 保判别力（#232）。"""
    import sys

    slow_mjs = tmp_path / "slow_archify.mjs"
    slow_mjs.write_text(
        "import { spawn } from 'node:child_process';\n"
        "spawn(process.env.VRP_TEST_PY, ['-c', 'import time; time.sleep(90)'],"
        " { stdio: ['ignore', 'inherit', 'inherit'] });\n"
        "setTimeout(() => {}, 90000);\n",
        encoding="utf-8",
    )
    assert sys.executable
    return slow_mjs


def test_run_archify_timeout_tree_killed(tmp_path, monkeypatch):
    """R-AO：archify 超时树杀——修前 _run_archify 裸 subprocess.run，TimeoutExpired
    从 helper 逃（POSIX 下 archify.mjs spawn 的孙进程持管道延迟交付，#84；Windows
    node job object 孙随父死仅逃逸面）。收编后 rc=None → 调用方 rc!=0 降级路径，
    诚实注记即返（探针 post-fix 2.76s vs 2s 预算）。"""
    import sys
    import time

    if shutil.which("node") is None:
        pytest.skip("node not found")
    monkeypatch.setenv("VRP_TEST_PY", sys.executable)
    slow_mjs = _mk_slow_archify_mjs(tmp_path)
    start = time.monotonic()
    rc, out, err = render._run_archify(
        slow_mjs, ["validate", "dataflow", str(tmp_path / "ir.json"), "--json"], timeout=2
    )
    wall = time.monotonic() - start
    assert rc is None
    assert "archify timed out after 2s" in err
    assert wall < 50, f"tree-kill must return within kill-path budget 2+30+15s (#232), wall={wall:.1f}s; orphan-held pipe would hang to sleep(90)"


def test_render_diagram_timeout_tree_killed(tmp_path, monkeypatch):
    """R-AO：render_chain._render_diagram 超时树杀——修前模块内捕 TimeoutExpired
    返回 'Command ... timed out after 2 seconds'（POSIX 孙持管道延迟交付，#84）；
    收编后 'timed out after Ns' 树杀即返（探针 post-fix 2.42s vs 2s 预算）。"""
    import sys
    import time

    if shutil.which("node") is None:
        pytest.skip("node not found")
    monkeypatch.setenv("VRP_TEST_PY", sys.executable)
    slow_mjs = _mk_slow_archify_mjs(tmp_path)
    monkeypatch.setattr(render_chain, "ARCHIFY_TIMEOUT", 2)
    staging = tmp_path / "staging"
    (staging / "ir").mkdir(parents=True)
    start = time.monotonic()
    html, err = render_chain._render_diagram(
        slow_mjs, staging, {"diagram_type": "dataflow"}, "probe", "dataflow"
    )
    wall = time.monotonic() - start
    assert html is None
    assert "timed out after 2s" in err, err
    assert wall < 50, f"tree-kill must return within kill-path budget 2+30+15s (#232), wall={wall:.1f}s; orphan-held pipe would hang to sleep(90)"


# ------------------------------------------- _arch_id Unicode 守卫（R-H #79）
# 病根：str.isalnum() 放过 Unicode 字母——中文目录/模块名（如 AI_Animation 的
# 01_动效库）曾生成含中文 id，违反 archify $defs/id ^[a-zA-Z][a-zA-Z0-9_-]*$
# （schema38，纯 ASCII）→ validate 拒 → L0 模块图降级。

_ARCH_ID_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]*$")


@pytest.mark.parametrize("raw", [
    "01_动效库",       # 实测项目目录（数字开头 + 中文）
    "动画模块",         # 纯中文模块 id
    "src/组件",        # 路径型目录
    "模块-Ⅻ",          # Unicode 数字/字母变体
    "«quoted»",        # 全非法字符（空清洗兜底）
])
def test_arch_id_unicode_inputs_match_archify_pattern(raw):
    assert _ARCH_ID_PATTERN.match(render._arch_id(raw))


@pytest.mark.parametrize("raw, expected", [
    ("api-gateway", "api-gateway"),
    ("core", "core"),
    ("01_tools", "n01_tools"),
    ("src/comp", "src-comp"),
])
def test_arch_id_ascii_inputs_unchanged(raw, expected):
    """ASCII 输入行为零变化（回归保护）。"""
    assert render._arch_id(raw) == expected


def test_architecture_ir_dir_fallback_unicode_dir(tmp_path):
    """AI_Animation 场景：中文目录名 → L0 目录聚合兜底 IR 组件 id 仍须过 archify 约束。"""
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f1', 'p', 'q', 'Function', 'n', '01_动效库/x.js', 1, 3, 'h')"
    )
    con.commit()
    con.close()
    con = _ro_con(repo)
    ir, _ = render.build_architecture_ir(repo, con)
    con.close()
    assert ir["meta"]["title"].startswith("L0 directory")
    for comp in ir["components"]:
        assert _ARCH_ID_PATTERN.match(comp["id"]), comp["id"]


def test_build_sarif_information_uri_points_to_real_repo(tmp_path):
    """SARIF driver.informationUri 须指向真实仓库（曾编造 DeusData URL，R-H #79）。"""
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = _ro_con(repo)
    sarif = render.build_sarif(repo, con, "0.0.0-test")
    con.close()
    assert sarif["runs"][0]["tool"]["driver"]["informationUri"] == "https://github.com/AH23333/VRP"


def test_structure_malformed_shapes_render_not_crash(tmp_path):
    """#292 C14：structure 载荷畸形（symbol_fids/layers/modules 非 list）不崩
    render 消费面——golden seed_fixture_db 直写 structure 无校验 → 可达；
    nav.py 同面防御先例（curate 已校验仍守，防御深度）。"""
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({
            "modules": [{"module_id": "m1", "name": "n", "layer": "l",
                         "responsibility": "r", "symbol_fids": 42}],
            "layers": None,
        }),),
    )
    con.commit()
    con.close()
    con = _ro_con(repo)
    # L0 架构 IR：组件仍从 module_id 构建（畸形 symbol_fids 只影响边聚合），
    # layers=None 无边界、fid 归属空无边——诚实降级不崩
    ir, _dropped = render._architecture_ir_from_structure(con, {
        "modules": [{"module_id": "m1", "layer": "l", "symbol_fids": 42}],
        "layers": None,
    })
    assert [c["id"] for c in ir["components"]] == ["m1"]
    assert ir["boundaries"] == [] and ir["connections"] == []
    # overview 节：畸形 symbol_fids 计 0、layers=None 诚实降级
    section = render._overview_section({"modules": [
        {"module_id": "m", "layer": "l", "symbol_fids": 42}], "layers": None}, 0, 0)
    assert section["title"] == "Project overview"
    # L1 模块迭代：module_id 有效则保留（symbol_fids=42 → fids=[] 诚实空模块）
    mods = render._iter_modules(con)
    assert mods and mods[0]["source"] == "structure" and mods[0]["fids"] == []
    # modules=None（非数组）过滤后空 → 目录聚合兜底（探针 C14e 场景）
    con2 = sqlite3.connect(repo / ".vrp" / "facts.db")
    con2.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({"modules": None, "layers": None}),),
    )
    con2.commit()
    con2.close()
    mods2 = render._iter_modules(con)
    assert mods2 and mods2[0]["source"] == "dirs"
    # fid→模块映射：畸形 symbol_fids 不产生归属
    fm = render._fid_to_mod_map({"modules": [{"module_id": "m", "symbol_fids": 42}]})
    assert fm == {}
    con.close()


def test_chain_load_slices_malformed_steps_acts_guarded(tmp_path):
    """#292 C5 同族（render_chain._load_slices）：steps/acts=42（truthy 非
    list）原穿过后 for-in 崩；守卫后过滤为空，该 slice 不出投影。"""
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO slices (slice_id, name, summary, status, payload_json)"
        " VALUES ('bad-steps', 'n', 's', 'active', ?)",
        (json.dumps({"steps": 42, "acts": 42}),),
    )
    con.commit()
    con.close()
    con = _ro_con(repo)
    rows = {r["fid"]: r for r in con.execute(
        "SELECT fid, name, label, file_path, start_line, end_line FROM symbols")}
    out = render_chain._load_slices(con, rows)
    con.close()
    assert "bad-steps" not in out  # steps 过滤为空 → 无 fids → 不出投影
    assert "flow" in out  # 合法 slice 不受影响


def test_chain_load_structure_malformed_mods_guarded(tmp_path):
    """#292 C14 同族（render_chain._load_structure）：mods=42（truthy 非
    list）→ None 降级（调用方走 L1/L2 兜底），非 len(42) 崩。"""
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO structure (payload_json, status, created_at) VALUES (?, 'active', 't')",
        (json.dumps({"modules": 42, "layers": None}),),
    )
    con.commit()
    con.close()
    con = _ro_con(repo)
    assert render_chain._load_structure(con) is None
    con.close()


# ------------------------------------------- #293 render_chain 深挖：截断诚实注记


def test_build_chain_slug_collision_keeps_both_module_trees(tmp_path):
    """#293 实锤：module_id slug 碰撞（"Alpha"/"alpha"）时 t/s1/s2a stem 无去重
    ——Pass3 shutil.move 互覆，index 两卡链同一页且内容是后写模块的树
    （curate 只校验 module_id 非空唯一，不限字符集，碰撞真实可达）。"""
    mjs = render.find_archify_mjs()
    if mjs is None:
        pytest.skip("archify sandbox not available")
    if shutil.which("node") is None:
        pytest.skip("node not in PATH")
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    mods = []
    for mid, prefix in (("Alpha", "alpha"), ("alpha", "beta")):
        fids = []
        for i in range(3):
            fp = f"pkg/{prefix}-real{i}.py"
            (repo / fp).parent.mkdir(parents=True, exist_ok=True)
            (repo / fp).write_text(f"def f_{prefix}_{i}():\n    pass\n", encoding="utf-8")
            fid = f"fid-{prefix}-{i}"
            con.execute(
                "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path,"
                " start_line, end_line, content_hash) VALUES (?, 'p', ?, 'Function', ?, ?, 1, 2, 'h')",
                (fid, f"pkg.f_{prefix}_{i}", f"f_{prefix}_{i}", fp))
            fids.append(fid)
        mods.append({"module_id": mid, "name": mid, "responsibility": mid,
                     "symbol_fids": fids, "layer": "L"})
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({"modules": mods, "layers": [{"name": "L", "may_depend_on": []}]}),))
    con.commit()
    con.close()
    out_chain = tmp_path / "chain"
    res = render_chain.build_chain(repo, out_chain, mjs)
    assert res["ok"] is True
    assert res["counts"]["modules"] == 2
    # 两模块入口树页共存（修复前：互覆只剩一份）
    assert (out_chain / "t-alpha-overview.html").is_file()
    assert (out_chain / "t-alpha-2-overview.html").is_file()
    idx = (out_chain / "index.html").read_text(encoding="utf-8")
    assert 'href="t-alpha-overview.html"' in idx
    assert 'href="t-alpha-2-overview.html"' in idx
    # 两页内容各归各（修复前：前写模块的树被后写覆盖）
    t1 = (out_chain / "t-alpha-overview.html").read_text(encoding="utf-8")
    t2 = (out_chain / "t-alpha-2-overview.html").read_text(encoding="utf-8")
    assert "alpha-real" in t1 and "beta-real" not in t1
    assert "beta-real" in t2 and "alpha-real" not in t2


def test_build_chain_global_file_page_cap_truncation_annotated(tmp_path, monkeypatch):
    """#293 实锤：全局文件页帽原就地 break 静默丢文件无注记
    （455 文件 400 页场景 54 文件无声消失；File 伪符号占帽——s0 实测
    AI 会把伪符号分进模块）——修后 pending 预收集 + 截断一次注记。"""
    mjs = render.find_archify_mjs()
    if mjs is None:
        pytest.skip("archify sandbox not available")
    if shutil.which("node") is None:
        pytest.skip("node not in PATH")
    monkeypatch.setattr(render_chain, "CHAIN_FILE_PAGES_CAP", 8)
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    fids = []
    for i in range(5):  # 真实符号文件（进 s3 网格）
        fp = f"pkg/real{i}.py"
        (repo / fp).parent.mkdir(parents=True, exist_ok=True)
        (repo / fp).write_text(f"def f{i}():\n    pass\n", encoding="utf-8")
        fid = f"fid-r{i}"
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path,"
            " start_line, end_line, content_hash) VALUES (?, 'p', ?, 'Function', ?, ?, 1, 2, 'h')",
            (fid, f"pkg.f{i}", f"f{i}", fp))
        fids.append(fid)
    for i in range(7):  # File 伪符号文件（不产网格但占文件页帽）
        fp = f"pkg/file{i}.py"
        (repo / fp).parent.mkdir(parents=True, exist_ok=True)
        (repo / fp).write_text("# pseudo\n", encoding="utf-8")
        fid = f"fid-p{i}"
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path,"
            " start_line, end_line, content_hash) VALUES (?, 'p', ?, 'File', ?, ?, 1, 1, 'h')",
            (fid, fp, fp, fp))
        fids.append(fid)
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({"modules": [{"module_id": "m1", "name": "m1", "responsibility": "r",
                                  "symbol_fids": fids, "layer": "L"}],
                     "layers": [{"name": "L", "may_depend_on": []}]}),))
    con.commit()
    con.close()
    out_chain = tmp_path / "chain"
    res = render_chain.build_chain(repo, out_chain, mjs)
    assert res["ok"] is True
    assert len(res["file_pages"]) == 8
    assert any("global file page cap" in n for n in res["notes"]), res["notes"]
    assert any("4 files over global file page cap 8" in n for n in res["notes"])


def test_build_arch_ir_link_cap_dropped_counted():
    """#293：build_arch_ir 返回 links_dropped（ARCH_LINKS_CAP 帽外连线对数）——
    原静默截断（72 对画 60 无声丢 12）。"""
    mod_entries = [{"module_id": f"m{i}", "entry": f"t-m{i}.html",
                    "layer": "L", "responsibility": "r"} for i in range(9)]
    cross = {(f"m{a}", f"m{b}"): 1 for a in range(9) for b in range(9) if a != b}
    ir, _clicks, _sn, _chips, dropped = render_chain.build_arch_ir(
        mod_entries, [{"name": "L", "may_depend_on": []}], cross)
    assert len(ir["connections"]) == 60
    assert dropped == 12


def test_module_edges_cap_truncation_counted(tmp_path):
    """#293：render._module_edges 返回 (edges, links_dropped)——top-60 截断
    对数外传（原静默）；9 模块 72 对 → 60 条 + dropped 12。"""
    con = sqlite3.connect(":memory:")
    try:
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
        fid_mod: dict[str, list[str]] = {}
        for a in range(9):
            for b in range(9):
                if a == b:
                    continue
                fa, fb = f"fid-s{a}{b}", f"fid-d{a}{b}"
                fid_mod[fa] = [f"m{a}"]
                fid_mod[fb] = [f"m{b}"]
                for f in (fa, fb):
                    con.execute(
                        "INSERT INTO symbols (fid, project, qualified_name, label, name,"
                        " file_path, start_line, end_line, content_hash)"
                        " VALUES (?, 'p', ?, 'Function', ?, 'x.py', 1, 2, 'h')",
                        (f, f, f))
                con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence)"
                            " VALUES (?, ?, 'CALLS', 'structural')", (fa, fb))
        con.commit()
        edges, dropped = render._module_edges(con, fid_mod)
        assert len(edges) == 60
        assert dropped == 12
        pairs = {(e["from"], e["to"]) for e in edges}
        assert len(pairs) == 60
    finally:
        con.close()


def test_render_report_architecture_links_truncation_annotated(tmp_path, monkeypatch):
    """#293：L0 连线 top-60 截断进 degraded 注记（render_report 消费面）——
    原静默截断，用户无从得知 12 对连线没画。"""
    monkeypatch.delenv("VRP_ARCHIFY_MJS", raising=False)
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    mods = []
    for i in range(9):
        fid = f"fid-m{i}"
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path,"
            " start_line, end_line, content_hash) VALUES (?, 'p', ?, 'Function', ?, 'pkg/x.py', 1, 2, 'h')",
            (fid, f"pkg.m{i}", f"m{i}"))
        mods.append({"module_id": f"m{i}", "name": f"m{i}", "responsibility": "r",
                     "symbol_fids": [fid], "layer": "L"})
    for a in range(9):
        for b in range(9):
            if a != b:
                con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence)"
                            " VALUES (?, ?, 'CALLS', 'structural')", (f"fid-m{a}", f"fid-m{b}"))
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({"modules": mods, "layers": [{"name": "L", "may_depend_on": []}]}),))
    con.commit()
    con.close()
    result = render.render_report(repo)
    assert any("architecture links truncated" in d for d in result["degraded"]), result["degraded"]


def test_module_edges_cross_chunk_edges_counted():
    """#299：_module_edges 分块双 IN 跨块边漏计修复——原查询
    (src IN chunk AND dst IN chunk) 只查同块内边，fid_mod 键数超
    FID_CHUNK(500) 时跨块边静默丢失（探针坐实：真值 20 条只计 10）；
    修复走 edges 全表扫 + Python 归属查表，跨块边全数计到。"""
    con = sqlite3.connect(":memory:")
    try:
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
        fid_mod: dict[str, list[str]] = {}
        for i in range(400):
            fid = f"fa{i:03d}"
            fid_mod[fid] = ["mod-a"]
            con.execute(
                "INSERT INTO symbols (fid, project, qualified_name, label, name,"
                " file_path, start_line, end_line, content_hash)"
                " VALUES (?, 'p', ?, 'Function', ?, 'a.py', 1, 2, 'h')",
                (fid, fid, fid))
        for i in range(400):
            fid = f"fb{i:03d}"
            fid_mod[fid] = ["mod-b"]
            con.execute(
                "INSERT INTO symbols (fid, project, qualified_name, label, name,"
                " file_path, start_line, end_line, content_hash)"
                " VALUES (?, 'p', ?, 'Function', ?, 'b.py', 1, 2, 'h')",
                (fid, fid, fid))
        # 块1 = fa000-399 + fb000-099；块2 = fb100-399
        # 块内对照边 10 条 + 跨块边 10 条（fa000 x fb1xx，任一单块查询不覆盖）
        for i in range(10):
            con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence)"
                        " VALUES ('fa000', ?, 'CALLS', 'structural')", (f"fb{i:03d}",))
        for i in range(100, 110):
            con.execute("INSERT INTO edges (src_fid, dst_fid, type, evidence)"
                        " VALUES ('fa000', ?, 'CALLS', 'structural')", (f"fb{i:03d}",))
        con.commit()
        edges, dropped = render._module_edges(con, fid_mod)
        got = {(e["from"], e["to"]): int(e["label"]) for e in edges}
        assert got.get(("mod-a", "mod-b")) == 20
        assert dropped == 0
    finally:
        con.close()


def test_verdicts_section_cap_truncated_annotated():
    """#299：_verdicts_section 呈现面 cap（VERDICTS_CAP=200）+ 截断可见注记——
    原全量渲染无帽无注记（万级 verdicts 撑爆 report.html）；T4 优先保留
    （行动项不因排序位置被 others 截断）；计数文字仍全量（诚实信号）。"""
    verdicts = [{"tid": f"t{i}", "type": "refactor", "status": "rolled_back"}
                for i in range(250)]
    verdicts.append({"tid": "t4-late", "type": "refactor",
                     "status": "needs_confirmation"})
    sec = render._verdicts_section(verdicts)
    assert sec["body"].count('<tr class="open">') == 200
    assert sec["body"].count('<tr class="t4">') == 1
    assert "t4-late" in sec["body"]
    assert "Showing 201 of 251 open verdicts (truncated)" in sec["body"]
    assert "251 open verdicts (1 T4 pending confirmation)" in sec["body"]


# ---------------------------------- #326 _fit_label 显示宽度感知


def test_fit_label_wide_chars_display_width():
    """#326：东亚宽字符计 2 列——24 汉字旧版全显示=48 列溢出，新版截到
    显示宽 <=24+省略号；mixed 串按显示宽度截断。"""
    import unicodedata

    from vrp.render import _fit_label

    def disp_w(s):
        return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in s)

    fitted = _fit_label("中" * 24, 24)
    assert fitted.endswith("…")
    assert disp_w(fitted) <= 24
    assert len(fitted) == 12  # 11 汉字 + 省略号

    mixed = _fit_label("a中b中" * 8, 24)
    assert mixed.endswith("…")
    assert disp_w(mixed) <= 24


def test_fit_label_ascii_zero_regression():
    """#326：ASCII 宽度 1，len 语义等价零变化——24 内原文、25 截断
    text[:23]+"…"（与旧版逐字节同）。"""
    from vrp.render import _fit_label

    assert _fit_label("abcdefghij" * 2, 24) == "abcdefghij" * 2
    assert _fit_label("abcdefghij" * 3, 24) == "abcdefghij" * 2 + "abc…"
    assert _fit_label("", 24) == ""


def test_mermaid_architecture_subgraph_quoted_special_chars():
    """#327：subgraph label 特殊字符 quoted 形式（修前裸 token 探针坐实
    三重断裂：label 含 `"` 断引号/空串出裸空行/括号断 ID 语法；
    引号内 `"`→`'` 转义与组件面 L511 同款先例）。"""
    ir = {
        "components": [{"id": "m1", "label": "ok"}],
        "connections": [],
        "boundaries": [
            {"label": 'bad"label', "wraps": ["m1"]},
            {"label": "", "wraps": ["m1"]},
            {"label": "带空格 中文(括号)", "wraps": ["m1"]},
        ],
    }
    src = render.mermaid_architecture(ir)
    assert '    subgraph "bad\'label"' in src, "双引号必须转义并整体 quoted"
    assert '    subgraph "group"' in src, "显式空串回退（.get default 不覆盖）"
    assert '    subgraph "带空格 中文(括号)"' in src, "空格/中文/括号 quoted 形式安全"


def test_report_shell_paper334_theme_shared_source(tmp_path, monkeypatch):
    """同源锁（#337）：report/module/symbol 页壳观感来自 render_theme paper334
    （archify v3.3.4 light 纸面）——令牌单一权威源，防样式漂移回硬编码。"""
    monkeypatch.setattr(render, "find_archify_mjs", lambda: None)
    repo = _mk_repo(tmp_path)
    _seed(repo)
    render.render_report(repo)
    out = repo / ".vrp" / "report"
    block = render.render_theme.theme_css_block("paper334")
    for name in ("report.html", "modules/m0-m1.html", "symbols/fid-a.html"):
        page = (out / name).read_text(encoding="utf-8")
        assert block in page, f"{name} 缺 paper334 令牌块（同源锁破坏）"
    p = render.render_theme.THEMES["paper334"]
    rep = (out / "report.html").read_text(encoding="utf-8")
    assert p["--bg"] in rep and p["--accent"] in rep
    assert "var(--tdb)" in rep, "zebra 表格必须走令牌"
    assert "var(--bad-soft)" in rep and "var(--caution-soft)" in rep, (
        "t4/open 行必须用语义色 soft 变体（v3.3.4 softened semantic fills）")


def test_architecture_ir_dir_fallback_unicode_dir_ids_unique(tmp_path):
    """#338：多中文目录 _arch_id 清洗坍缩（docs/构想、docs/评估…全→docs---）
    须去重——v3.3.4 校验器拒 "Component ids must be unique"（自仓 degraded
    实证：5 个中文子目录同 id 致 L0 降级）。label 保留中文。"""
    repo = _mk_repo(tmp_path)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    for i, d in enumerate(("docs/构想", "docs/评估", "docs/调研")):
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
            " VALUES (?, 'p', ?, 'Function', 'n', ?, 1, 3, 'h')",
            (f"f{i}", f"q{i}", f"{d}/x{i}.py"),
        )
    con.commit()
    con.close()
    con = _ro_con(repo)
    ir, _ = render.build_architecture_ir(repo, con)
    con.close()
    ids = [c["id"] for c in ir["components"]]
    assert len(ids) == len(set(ids)) == 3, ids
    assert ids[0] == "docs---" and "docs----2" in ids, ids
    labels = " ".join(c["label"] for c in ir["components"])
    assert "构想" in labels and "评估" in labels, "label 保留中文（id 才是锚点）"


def test_architecture_ir_from_structure_unicode_collision_ids_unique(tmp_path):
    """#338：structure 分支中文 module_id 清洗坍缩须去重，且 components/
    boundaries.wraps/fid 归属三处 id 同源一致（去重后引用不断链）。"""
    repo = _mk_repo(tmp_path)
    _seed(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.execute(
        "INSERT INTO structure (payload_json, status) VALUES (?, 'active')",
        (json.dumps({
            "layers": [{"name": "L"}],
            "modules": [
                {"module_id": "docs/构想", "name": "n1", "layer": "L",
                 "responsibility": "r", "symbol_fids": ["fid-a"]},
                {"module_id": "docs/评估", "name": "n2", "layer": "L",
                 "responsibility": "r", "symbol_fids": ["fid-b"]},
            ],
        }),),
    )
    con.commit()
    con.close()
    con = _ro_con(repo)
    ir, _ = render.build_architecture_ir(repo, con)
    con.close()
    assert ir["meta"]["title"].startswith("L0 structure")
    ids = [c["id"] for c in ir["components"]]
    assert len(ids) == len(set(ids)) == 2, ids
    assert "docs---" in ids and "docs----2" in ids, ids
    wraps = ir["boundaries"][0]["wraps"]
    assert sorted(wraps) == sorted(ids), "wraps 必须引用去重后 id（不断链）"


def test_chain_shell_theme_tokens_shared_source(tmp_path):
    """同源锁（#339）：chain 壳四页（图页工具条/文件页/slice 页/索引页）
    观感令牌来自 render_theme archify（暗色）——四块 71 处同值 hex→var()
    映射+注入 _ARCH_THEME_CSS 令牌块，观感字节级零变化；防样式漂移回硬编码。"""
    if render.find_archify_mjs() is None or shutil.which("node") is None:
        pytest.skip("archify/node not available")
    repo = _mk_repo(tmp_path)
    _seed(repo)
    _seed_files(repo)
    render.render_report(repo)
    out = repo / ".vrp" / "report"
    block = render.render_theme.theme_css_block("archify", "dark")
    for name in ("chain/index.html", "chain/s4f-pkg-x.html"):
        p = out / name
        assert p.is_file(), f"{name} 未生成"
        t = p.read_text(encoding="utf-8")
        assert block in t, f"{name} 缺 archify 令牌块（同源锁破坏）"
    idx = (out / "chain" / "index.html").read_text(encoding="utf-8")
    assert "var(--accent)" in idx, "索引页 accent 未走令牌"
    fp = (out / "chain" / "s4f-pkg-x.html").read_text(encoding="utf-8")
    assert "var(--bg)" in fp and "var(--border)" in fp, "文件页 bg/border 未走令牌"

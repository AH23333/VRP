"""#269 B6-4' 件 1 测试：通用 pytest 调用对采集器（全夹具零真件）。

qn 对齐规则（{project}.{相对路径点接}.{co_qualname}）单元面 + 真进程内
pytest.main 采集集成面（tmp 仓自含 pkg/tests，互不污染——包名唯一化）。
"""

import json
import sqlite3
from pathlib import Path

from vrp import pytest_trace_collect as ptc
from vrp import traces

SCHEMA = Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql"


# ---------- 单元面：qn 规则与过滤 ----------


def test_qn_rule_nested_path(tmp_path):
    c = ptc.TraceCollector(tmp_path / "repo", project="proj")
    qn = c._qn(str(tmp_path / "repo" / "pkg" / "sub" / "mod.py"), "plain")
    assert qn == "proj.pkg.sub.mod.plain"


def test_qn_rule_class_method(tmp_path):
    c = ptc.TraceCollector(tmp_path / "repo", project="proj")
    qn = c._qn(str(tmp_path / "repo" / "pkg" / "mod.py"), "Thing.bump")
    assert qn == "proj.pkg.mod.Thing.bump"


def test_qn_rule_init_py_drops_init_segment(tmp_path):
    """#270 dogfood 修复钉：__init__.py 内符号 qn 去 __init__ 段（Python import
    语义，与静态 ETL symbols.qualified_name 对齐——MarketTwin 17 对 unresolved 根因）。"""
    c = ptc.TraceCollector(tmp_path / "repo", project="proj")
    qn = c._qn(str(tmp_path / "repo" / "pkg" / "__init__.py"), "enabled")
    assert qn == "proj.pkg.enabled"


def test_qn_rule_root_init_py_edge(tmp_path):
    """根 __init__.py 边界：段全消后前缀= "{project}."（模块即 project 自身）。"""
    c = ptc.TraceCollector(tmp_path / "repo", project="proj")
    qn = c._qn(str(tmp_path / "repo" / "__init__.py"), "top")
    assert qn == "proj.top"


def test_qn_excludes_locals_qualname(tmp_path):
    c = ptc.TraceCollector(tmp_path / "repo", project="proj")
    assert c._qn(str(tmp_path / "repo" / "pkg" / "mod.py"), "outer.<locals>.inner") is None


def test_qn_excludes_outside_root(tmp_path):
    c = ptc.TraceCollector(tmp_path / "repo", project="proj")
    assert c._qn(str(tmp_path / "elsewhere" / "mod.py"), "f") is None


def test_qn_excludes_non_py(tmp_path):
    c = ptc.TraceCollector(tmp_path / "repo", project="proj")
    assert c._qn(str(tmp_path / "repo" / "pkg" / "data.txt"), "f") is None


def test_qn_excludes_own_module_file(tmp_path):
    c = ptc.TraceCollector(tmp_path / "repo", project="proj")
    assert c._qn(c._own_file, "collect") is None


def test_qn_prefix_cache_short_circuits(tmp_path):
    """前缀缓存命中：同 filename 二询零重算（缓存值一致）；"" 哨兵表 None。"""
    c = ptc.TraceCollector(tmp_path / "repo", project="proj")
    fn = str(tmp_path / "repo" / "pkg" / "mod.py")
    assert c._qn_prefix(fn) == "proj.pkg.mod."
    assert fn in c._prefix_cache and c._prefix_cache[fn] == "proj.pkg.mod."
    assert c._qn_prefix(fn) == "proj.pkg.mod."  # 命中缓存
    outside = str(tmp_path / "elsewhere" / "mod.py")
    assert c._qn_prefix(outside) is None
    assert c._prefix_cache[outside] == ""  # "" 哨兵（非"未查"）


def test_default_label_format():
    assert ptc.default_label().startswith("pytest-")
    assert len(ptc.default_label()) == len("pytest-YYYYMMDD")


# ---------- 集成面：真进程内 pytest.main 采集 ----------


def _mk_repo(tmp_path: Path, pkg: str, test_name: str) -> Path:
    repo = tmp_path / "repo"
    (repo / pkg).mkdir(parents=True)
    (repo / pkg / "__init__.py").write_text("", encoding="utf-8")
    (repo / pkg / "mod.py").write_text(
        "def plain(x):\n"
        "    return x + 1\n"
        "\n"
        "\n"
        "class Thing:\n"
        "    def bump(self):\n"
        "        return 1\n"
        "\n"
        "\n"
        "def uses_local():\n"
        "    def inner():\n"
        "        return 2\n"
        "    return inner()\n"
        "\n"
        "\n"
        "def calls_all():\n"
        "    plain(1)\n"
        "    Thing().bump()\n"
        "    uses_local()\n",
        encoding="utf-8",
    )
    (repo / "conftest.py").write_text("", encoding="utf-8")  # root 上 sys.path（pkg 可导入）
    (repo / "tests").mkdir()
    (repo / "tests" / f"{test_name}.py").write_text(
        f"from {pkg}.mod import calls_all, plain\n"
        "\n"
        "\n"
        "def test_one():\n"
        "    assert plain(2) == 3\n"
        "\n"
        "\n"
        "def test_two():\n"
        "    calls_all()\n",
        encoding="utf-8",
    )
    return repo


def _collect_args(repo: Path) -> list[str]:
    return [
        str(repo / "tests"),
        "-q",
        "-p",
        "no:cacheprovider",
        "--rootdir",
        str(repo),
    ]


def test_collect_real_pytest_run(tmp_path):
    """真采集：test→pkg、pkg 内互调全捕获；<locals> 排除；自环零；qn 全对齐规则。"""
    repo = _mk_repo(tmp_path, "pkgone", "test_one_a")
    payload, rc = ptc.collect(repo, _collect_args(repo), label="smoke")
    assert rc == 0 and payload["label"] == "smoke"
    pairs = {(t["caller"], t["callee"]): t["count"] for t in payload["traces"]}
    # test 函数 → pkg 函数
    assert pairs.get(("repo.tests.test_one_a.test_one", "repo.pkgone.mod.plain")) == 1
    assert pairs.get(("repo.tests.test_one_a.test_two", "repo.pkgone.mod.calls_all")) == 1
    # pkg 内互调（含方法 co_qualname 点接）
    assert pairs.get(("repo.pkgone.mod.calls_all", "repo.pkgone.mod.plain")) == 1
    assert pairs.get(("repo.pkgone.mod.calls_all", "repo.pkgone.mod.Thing.bump")) == 1
    assert pairs.get(("repo.pkgone.mod.calls_all", "repo.pkgone.mod.uses_local")) == 1
    # 过滤面
    assert all("<" not in q for pair in pairs for q in pair)  # <locals> 族排除
    assert all(caller != callee for caller, callee in pairs)  # 自环零
    # 形状过 vrp traces 摄取守卫（中立 JSON 直摄证明）
    assert traces._pair_counts(payload["traces"]) == pairs


def test_collect_roundtrip_ingest_traces(tmp_path):
    """往返：全 qn 入符号表后 `vrp traces` 摄取——全存零 unresolved。"""
    repo = _mk_repo(tmp_path, "pkgtwo", "test_one_b")
    payload, rc = ptc.collect(repo, _collect_args(repo), label="rt")
    assert rc == 0
    f = tmp_path / "traces.json"
    f.write_text(json.dumps(payload), encoding="utf-8")
    facts = tmp_path / "facts"
    (facts / ".vrp").mkdir(parents=True)
    con = sqlite3.connect(facts / ".vrp" / "facts.db")
    try:
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
        qns = sorted({qn for pair in payload["traces"] for qn in (pair["caller"], pair["callee"])})
        for i, qn in enumerate(qns):
            con.execute(
                "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path,"
                " start_line, end_line, content_hash) VALUES (?, 'p', ?, 'Function', ?, 'src/x.py', 1, 3, 'h')",
                (f"f{i}", qn, qn),
            )
        con.commit()
        out = traces.ingest_traces(con, f, label="rt")
    finally:
        con.close()
    assert out["ok"] and out["label"] == "rt"
    assert out["stored_pairs"] == len(payload["traces"])
    assert out["skipped_unresolved"] == 0 and out["unresolved_sample"] == []


def test_main_cli_writes_json(tmp_path, capsys):
    """python -m 入口：REMAINDER 解析+落盘+stdout 收据。"""
    repo = _mk_repo(tmp_path, "pkgthree", "test_one_c")
    out = tmp_path / "sub" / "t.json"
    rc = ptc._main(
        ["--out", str(out), "--label", "cli-run", "--root", str(repo)] + _collect_args(repo)
    )
    assert rc == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["label"] == "cli-run" and payload["traces"]
    receipt = capsys.readouterr().out
    assert "collected" in receipt and str(out) in receipt


def test_profile_records_call_pairs(tmp_path):
    """#370 清偿席 0.8047：_profile 直测——sys.setprofile 挂钩下真文件
    嵌套调用记 caller→callee 对；try/finally 恒卸钩。"""
    import importlib.util
    import sys

    repo = tmp_path / "repo"
    pkg = repo / "pkgsix"
    pkg.mkdir(parents=True)
    (pkg / "mod.py").write_text(
        "def callee():\n    return 1\n\n\ndef caller():\n    return callee()\n",
        encoding="utf-8",
    )
    spec = importlib.util.spec_from_file_location("pkgsix_mod", pkg / "mod.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    c = ptc.TraceCollector(repo, project="proj")
    sys.setprofile(c._profile)
    try:
        mod.caller()
    finally:
        sys.setprofile(None)
    assert any("caller" in src and "callee" in dst for src, dst in c.pairs)

"""S7 架构执法单元 + mocked E2E（真 lint-imports E2E 见 tests/deep/test_deep_s7_enforce.py）。"""

import json
import os
import sqlite3
import time
from pathlib import Path

import pytest

from vrp import cli, s7_enforce

SCHEMA = Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql"

# 探针实测输出格式（work/probe_r4_forbidden.py，2026-11-05）
CANNED_BROKEN = """
---------
Contracts
---------

Analyzed 5 files, 1 dependencies.
---------------------------------

layer: core must not import interface BROKEN

Contracts: 0 kept, 1 broken.


----------------
Broken contracts
----------------

layer: core must not import interface
-------------------------------

pkgcore.s0 is not allowed to import pkgiface.cli:

-   pkgcore.s0 -> pkgiface.cli (l.2)

"""

STRUCTURE = json.dumps(
    {
        "modules": [
            {"module_id": "core-mod", "name": "核心", "responsibility": "算", "symbol_fids": ["f1"], "layer": "core"},
            {"module_id": "iface-mod", "name": "接口", "responsibility": "面", "symbol_fids": ["f2"], "layer": "interface"},
        ],
        "layers": [
            {"name": "core", "may_depend_on": []},
            {"name": "interface", "may_depend_on": ["core"]},
        ],
    },
    ensure_ascii=False,
)


def _mk_repo(tmp_path: Path, structure: str | None = STRUCTURE, status: str = "active") -> Path:
    repo = tmp_path / "repo"
    (repo / ".vrp").mkdir(parents=True)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    # a() 覆盖 1-4 行：违例 import 落在函数内（line 2）→ 锚定 f1
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f1', 'p', 'pkgcore.s0.a', 'Function', 'a', 'pkgcore/s0.py', 1, 4, 'h')"
    )
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f2', 'p', 'pkgiface.cli.c', 'Function', 'c', 'pkgiface/cli.py', 1, 2, 'h')"
    )
    con.execute("INSERT INTO meta (key, value) VALUES ('git_head', '')")
    if structure is not None:
        con.execute(
            "INSERT INTO structure (payload_json, status, created_at) VALUES (?, ?, 't')",
            (structure, status),
        )
    con.commit()
    con.close()
    (repo / "pkgcore").mkdir()
    (repo / "pkgcore" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkgcore" / "s0.py").write_text(
        "def a():\n    import pkgiface.cli as _cli\n\n    return 1\n", encoding="utf-8"
    )
    (repo / "pkgiface").mkdir()
    (repo / "pkgiface" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkgiface" / "cli.py").write_text("def c():\n    return 3\n", encoding="utf-8")
    return repo


def _con(repo: Path) -> sqlite3.Connection:
    return sqlite3.connect(repo / ".vrp" / "facts.db")


# ------------------------------------------------------------------ unit


def test_dotted_variants():
    assert s7_enforce._dotted("vrp/s1_cbm.py") == "vrp.s1_cbm"
    assert s7_enforce._dotted("a\\b\\c.py") == "a.b.c"
    assert s7_enforce._dotted("pkg/__init__.py") == "pkg"
    assert s7_enforce._dotted("pkg/sub/__init__.py") == "pkg.sub"
    assert s7_enforce._dotted("src/a.ts") is None
    assert s7_enforce._dotted("__init__.py") is None
    assert s7_enforce._dotted(".vrp/x.py") is None


def test_dotted_to_paths_candidates():
    assert s7_enforce._dotted_to_paths("pkgcore.s0") == ["pkgcore/s0/__init__.py", "pkgcore/s0.py"]
    assert s7_enforce._dotted_to_paths("pkgiface") == ["pkgiface/__init__.py", "pkgiface.py"]


@pytest.mark.parametrize(
    "lang,file_path",
    [
        ("go", "pkg/main.go"),
        ("c", "pkg/main.c"),
        ("objc", "pkg/main.m"),
        ("ts", "pkg/main.ts"),
    ],
)
def test_derive_engine_shared_fid_multi_module(lang, file_path):
    """#291 横向：fid 单归属同病 20 引擎批量修复——con-only 引擎参数化钉面。

    旧 {f: mid for ...} 字典推导后者覆盖前者 → 前序模块容器静默丢失
    （与主引擎 derive_containers 同病，探针实证契约数 0 → 违例零执法）；
    修复后与 _cross_language_edges 多归属语义对齐。计数引擎（c/objc/ts）
    的 c_files 等额外头部行不影响归属面。
    """
    import importlib

    mod = importlib.import_module(f"vrp.s7_enforce_{lang}")
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('fX', 'p', 'pkg.main.x', 'Function', 'x', ?, 1, 2, 'h')",
        (file_path,),
    )
    payload = {
        "modules": [
            {"module_id": "M1", "layer": "L1", "symbol_fids": ["fX"]},
            {"module_id": "M2", "layer": "L2", "symbol_fids": ["fX"]},
        ],
        "layers": [
            {"name": "L1", "may_depend_on": []},
            {"name": "L2", "may_depend_on": []},
        ],
    }
    derived = mod.derive_c_containers(con, payload) if lang == "c" else (
        mod.derive_go_containers(con, payload) if lang == "go" else (
            mod.derive_objc_containers(con, payload) if lang == "objc" else
            mod.derive_ts_containers(con, payload)
        )
    )
    assert derived["containers"] == {"M1": ["pkg"], "M2": ["pkg"]}
    con.close()


def test_derive_containers_shared_fid_multi_module():
    """#291：同一 fid 被多模块声明（curate 不禁 symbol_fids 重叠）→ 容器多归属。

    与 _cross_language_edges 的"一 fid 可属多模块"语义对齐；旧字典推导
    后者覆盖前者 → 前序模块容器静默丢失 → build_contracts 层对契约全跳过
    （探针实证契约数 0）→ 违例零执法。
    """
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('fX', 'p', 'pkg.shared.s', 'Function', 's', 'pkg/shared.py', 1, 2, 'h')"
    )
    payload = {
        "modules": [
            {"module_id": "M1", "layer": "L1", "symbol_fids": ["fX"]},
            {"module_id": "M2", "layer": "L2", "symbol_fids": ["fX"]},
        ],
        "layers": [
            {"name": "L1", "may_depend_on": []},
            {"name": "L2", "may_depend_on": []},
        ],
    }
    derived = s7_enforce.derive_containers(con, payload)
    assert derived["containers"] == {"M1": ["pkg.shared"], "M2": ["pkg.shared"]}
    # 端到端：层对契约不再因容器丢失而全跳过
    built = s7_enforce.build_contracts(payload, derived["containers"])
    assert [c["id"] for c in built["contracts"]] == ["layer-L1-L2", "layer-L2-L1"]
    con.close()


def test_forbidden_pairs_linear_stack():
    payload = {
        "layers": [
            {"name": "top", "may_depend_on": ["middle"]},
            {"name": "middle", "may_depend_on": ["bottom"]},
            {"name": "bottom", "may_depend_on": []},
        ]
    }
    assert s7_enforce._forbidden_pairs(payload) == [
        ("bottom", "middle"),
        ("bottom", "top"),
        ("middle", "top"),
        ("top", "bottom"),  # 传递违例：may_depend_on 只豁免直连，top 直 import bottom 同样违规
    ]


def test_forbidden_pairs_dag():
    payload = {
        "layers": [
            {"name": "core", "may_depend_on": []},
            {"name": "interface", "may_depend_on": ["core"]},
        ]
    }
    assert s7_enforce._forbidden_pairs(payload) == [("core", "interface")]


def test_rule_pair_fields_and_text():
    layers = {"core", "interface"}
    assert s7_enforce._rule_pair({"rule": "r", "from_layer": "core", "to_layer": "interface"}, layers) == ("core", "interface")
    assert s7_enforce._rule_pair({"rule": "core 不许 import interface"}, layers) == ("core", "interface")
    assert s7_enforce._rule_pair({"rule": "core must not import interface"}, layers) == ("core", "interface")
    assert s7_enforce._rule_pair({"rule": "文档要写清楚"}, layers) is None
    assert s7_enforce._rule_pair({"rule": "core 不许 import ghost"}, layers) is None


def test_build_contracts_dedup_and_unenforced():
    payload = {
        "modules": [
            {"module_id": "m1", "name": "n", "responsibility": "r", "symbol_fids": ["f1"], "layer": "core"},
            {"module_id": "m2", "name": "n", "responsibility": "r", "symbol_fids": ["f2"], "layer": "interface"},
        ],
        "layers": [
            {"name": "core", "may_depend_on": []},
            {"name": "interface", "may_depend_on": ["core"]},
        ],
        "rules": [
            {"rule": "core 不许 import interface"},  # 与 DAG 对去重
            {"rule": "core must not import interface"},
            {"rule": "接口层不许有人乱 import 第三方"},  # 映射不出 → unenforced_rules
        ],
    }
    built = s7_enforce.build_contracts(payload, {"m1": ["pkgcore.s0"], "m2": ["pkgiface.cli"]})
    assert len(built["contracts"]) == 1
    contract = built["contracts"][0]
    assert contract["source_layer"] == "core"
    assert contract["forbidden_layer"] == "interface"
    assert contract["source_modules"] == ["pkgcore.s0"]
    assert contract["forbidden_modules"] == ["pkgiface.cli"]
    assert built["unenforced_rules"] == ["接口层不许有人乱 import 第三方"]
    assert built["unenforced_layers"] == []


def test_build_contracts_reports_undeclared_layer():
    """诚实性：模块引用了 layers[] 未声明的层（笔误/漏声明）→ 必须上报，且绝不猜测生成契约。"""
    payload = {
        "modules": [
            {"module_id": "m1", "name": "n", "responsibility": "r", "symbol_fids": ["f1"], "layer": "core"},
            {"module_id": "m2", "name": "n", "responsibility": "r", "symbol_fids": ["f2"], "layer": "app"},  # 未声明
        ],
        "layers": [{"name": "core", "may_depend_on": []}],
    }
    built = s7_enforce.build_contracts(payload, {"m1": ["pkgcore.s0"], "m2": ["pkgapp.svc"]})
    assert built["unenforced_layers"] == ["app"]
    # 只上报不猜测：未声明层的 may_depend_on 未知，任何契约不得引用它
    assert all(c["source_layer"] != "app" and c["forbidden_layer"] != "app" for c in built["contracts"])


def test_build_contracts_reports_declared_moduleless_layer():
    """诚实性：layers[] 声明了但没有任何模块引用的层 → 必须上报（否则该层静默消失）。"""
    payload = {
        "modules": [
            {"module_id": "m1", "name": "n", "responsibility": "r", "symbol_fids": ["f1"], "layer": "core"},
        ],
        "layers": [
            {"name": "core", "may_depend_on": []},
            {"name": "ghost", "may_depend_on": ["core"]},  # 声明了但无模块引用
        ],
    }
    built = s7_enforce.build_contracts(payload, {"m1": ["pkgcore.s0"]})
    assert built["unenforced_layers"] == ["ghost"]
    assert all(c["source_layer"] != "ghost" and c["forbidden_layer"] != "ghost" for c in built["contracts"])


def test_build_contracts_unenforced_layers_union_sorted():
    """三类无执法层（无容器/声明未用/引用未声明）并集去重排序。"""
    payload = {
        "modules": [
            {"module_id": "m1", "name": "n", "responsibility": "r", "symbol_fids": ["f1"], "layer": "typo-app"},
            {"module_id": "m2", "name": "n", "responsibility": "r", "symbol_fids": ["f2"], "layer": "orphan"},
        ],
        "layers": [
            {"name": "core", "may_depend_on": []},       # 声明未用（也无模块引用）
            {"name": "ghost", "may_depend_on": ["core"]},  # 声明未用
            {"name": "orphan", "may_depend_on": ["core"]},  # 引用了但无容器
        ],
    }
    built = s7_enforce.build_contracts(payload, {"m1": ["pkgapp.svc"], "m2": []})
    assert built["unenforced_layers"] == ["core", "ghost", "orphan", "typo-app"]


def test_build_config_shape():
    contracts = [
        {
            "name": "layer: core must not import interface",
            "source_modules": ["pkgcore.s0"],
            "forbidden_modules": ["pkgiface.cli"],
        }
    ]
    text = s7_enforce.build_config(contracts, ["pkgcore", "pkgiface"])
    assert "[importlinter]" in text
    assert "root_packages =" in text
    assert "    pkgcore" in text and "    pkgiface" in text
    assert "[importlinter:contract:contract-0]" in text
    assert "name = layer: core must not import interface" in text
    assert "type = forbidden" in text
    assert "source_modules =" in text and "    pkgcore.s0" in text
    assert "forbidden_modules =" in text and "    pkgiface.cli" in text


def test_enforceable_container_shapes(tmp_path):
    repo = tmp_path
    (repo / "pkg").mkdir()
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "noinit").mkdir()  # 顶层无 __init__.py：命名空间包，import-linter 可执法
    (repo / "root_helper.py").write_text("", encoding="utf-8")  # 根级 .py：模块非包
    (repo / "bench-agent").mkdir()  # 连字符目录：非法标识符组件
    assert s7_enforce._enforceable_container(repo, "pkg.sub.mod")
    assert s7_enforce._enforceable_container(repo, "pkg")  # __init__.py 本身
    assert s7_enforce._enforceable_container(repo, "noinit.mod")  # 命名空间包
    assert not s7_enforce._enforceable_container(repo, "root_helper")
    assert not s7_enforce._enforceable_container(repo, "bench-agent.run")
    assert not s7_enforce._enforceable_container(repo, "missing_top.mod")  # 顶层不存在


def test_filter_contracts_unenforceable_containers(tmp_path):
    repo = tmp_path
    (repo / "pkg").mkdir()
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    contracts = [
        {
            "id": "c1",
            "name": "layer: core must not import interface",
            "source_modules": ["pkg.s0", "root_helper"],
            "forbidden_modules": ["pkg.other", "noinit.mod"],
        },
        {
            "id": "c2",
            "name": "layer: core must not import outer",
            "source_modules": ["bench-agent.run"],
            "forbidden_modules": ["pkg.other"],
        },
    ]
    kept, dropped = s7_enforce._filter_contracts(repo, contracts)
    assert [c["id"] for c in kept] == ["c1"]
    assert kept[0]["source_modules"] == ["pkg.s0"]
    assert kept[0]["forbidden_modules"] == ["pkg.other"]
    assert dropped == ["bench-agent.run", "noinit.mod", "root_helper"]


def test_filter_contracts_all_dropped(tmp_path):
    repo = tmp_path
    contracts = [
        {
            "id": "c1",
            "name": "layer: a must not import b",
            "source_modules": ["root_helper"],
            "forbidden_modules": ["bench-agent.run"],
        }
    ]
    kept, dropped = s7_enforce._filter_contracts(repo, contracts)
    assert kept == []
    assert dropped == ["bench-agent.run", "root_helper"]


def test_parse_broken_canned_probe_output():
    violations = s7_enforce.parse_broken(CANNED_BROKEN)
    assert violations == [
        {
            "contract": "layer: core must not import interface",
            "importer": "pkgcore.s0",
            "imported": "pkgiface.cli",
            "line": 2,
        }
    ]


# tsa dogfood 实测输出（work/probe_r4_tsa_raw.py，2026-11-05）：
# 聚合组与明细组同链双列 + 描述行 ~70 字符折行（折行片段无冒号尾）
CANNED_TSA_BROKEN = """
---------
Contracts
---------

Analyzed 1012 files, 3112 dependencies.
---------------------------------------

layer: core must not import interface BROKEN

Contracts: 0 kept, 1 broken.


----------------
Broken contracts
----------------

layer: core must not import interface
-------------------------------

tree_sitter_analyzer.core is not allowed to import tree_sitter_analyzer.api:

-   tree_sitter_analyzer.core.query_service -> tree_sitter_analyzer.api (l.320)


tree_sitter_analyzer.core.query_service is not allowed to import
tree_sitter_analyzer.api:

-   tree_sitter_analyzer.core.query_service -> tree_sitter_analyzer.api (l.320)

"""


def test_parse_broken_dedups_aggregate_and_detail_groups():
    violations = s7_enforce.parse_broken(CANNED_TSA_BROKEN)
    assert violations == [
        {
            "contract": "layer: core must not import interface",
            "importer": "tree_sitter_analyzer.core.query_service",
            "imported": "tree_sitter_analyzer.api",
            "line": 320,
        }
    ]


# tsa 冒烟真实输出形态（2026-11-06，COLUMNS 钉宽后不折行）：多链/多头行号多值/
# 链尾边行/同边跨契约
CANNED_MULTI_CHAIN_BROKEN = """
---------
Contracts
---------

Analyzed 1139 files, 3325 dependencies.
---------------------------------------

layer: analysis must not import infrastructure BROKEN
layer: benchmark must not import analysis BROKEN

Contracts: 0 kept, 2 broken.


----------------
Broken contracts
----------------

layer: analysis must not import infrastructure
----------------------------------------------

t1.a is not allowed to import t1.w:

-   t1.a -> t1.b (l.13)
    t1.b -> t1.c (l.245)
    t1.c -> t1.w (l.154, l.203)

-   t1.a -> t1.d (l.14, l.224)
    t1.d -> t1.w (l.234)


layer: benchmark must not import analysis
-----------------------------------------

t2.h is not allowed to import t1.a:

-   t2.h -> t1.n (l.51)
    t1.n -> t1.a (l.330)


layer: benchmark must not import infrastructure
-----------------------------------------------

t2.h is not allowed to import t1.w:

-   t2.h -> t1.n (l.51)
    t1.n -> t1.w (l.203)

-   t2.h -> t1.s (l.52)
    t1.s -> t1.w (l.234)

"""


def test_parse_broken_multi_chain_tsa_style():
    """多链真实输出：契约归属不污染、多头行号取首、同边跨契约不去重。"""
    violations = s7_enforce.parse_broken(CANNED_MULTI_CHAIN_BROKEN)
    assert violations == [
        {"contract": "layer: analysis must not import infrastructure", "importer": "t1.a", "imported": "t1.b", "line": 13},
        {"contract": "layer: analysis must not import infrastructure", "importer": "t1.a", "imported": "t1.d", "line": 14},
        {"contract": "layer: benchmark must not import analysis", "importer": "t2.h", "imported": "t1.n", "line": 51},
        {"contract": "layer: benchmark must not import infrastructure", "importer": "t2.h", "imported": "t1.n", "line": 51},
        {"contract": "layer: benchmark must not import infrastructure", "importer": "t2.h", "imported": "t1.s", "line": 52},
    ]


# ------------------------------------------------------------ run() mocked


def _mock_exec(rc, stdout, calls=None):
    def fake(bin_path, repo, config, timeout):
        if calls is not None:
            calls.append({"config": Path(config).name, "cwd": str(repo)})
        return rc, stdout

    return fake


def test_run_skipped_no_structure(tmp_path):
    repo = _mk_repo(tmp_path, structure=None)
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "skipped"
    assert "no ingested structure" in out["reason"]


def test_run_skipped_not_active(tmp_path):
    repo = _mk_repo(tmp_path, status="stale")
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "skipped"
    assert "status=stale" in out["reason"]


def test_run_language_unsupported(tmp_path):
    repo = _mk_repo(tmp_path, structure=None)
    con = _con(repo)
    # .hs 仍不在支持清单（.py/.ts/.go/.rs/.java/.zig/.lua 均已路由对应引擎；
    # Haskell 无 CBM 符号支持不入选，长期保持 unsupported 样本）
    con.execute("UPDATE symbols SET file_path = 'src/main.hs'")
    con.execute(
        "INSERT INTO structure (payload_json, status, created_at) VALUES (?, 'active', 't')",
        (STRUCTURE,),
    )
    con.commit()
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "language-unsupported"
    assert ".hs" in out["reason"]
    assert "dependency-cruiser" in out["reason"]  # 支持清单列各引擎（.lua 已路由 lua 引擎，此处用 .hs）


def test_run_enforcer_not_found(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    monkeypatch.setattr(s7_enforce, "find_import_linter", lambda: None)
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "enforcer-not-found"
    assert "VRP_IMPORT_LINTER_BIN" in out["reason"]
    assert out["contracts"] == 1
    assert not (repo / ".vrp" / f"importlinter-{os.getpid()}.ini").exists()


def test_run_not_enforceable_single_layer(tmp_path):
    single = json.dumps(
        {
            "modules": [
                {"module_id": "m1", "name": "n", "responsibility": "r", "symbol_fids": ["f1"], "layer": "only"},
            ],
            "layers": [{"name": "only", "may_depend_on": []}],
        }
    )
    repo = _mk_repo(tmp_path, structure=single)
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "not-enforceable"
    assert "no derivable contracts" in out["reason"]


# 结构含不可执法容器（tsa 冒烟实证形态）：core 层合法包 + interface 层混入根级 .py
MIXED_STRUCTURE = json.dumps(
    {
        "modules": [
            {"module_id": "core-mod", "name": "核心", "responsibility": "算", "symbol_fids": ["f1"], "layer": "core"},
            {"module_id": "iface-mod", "name": "接口", "responsibility": "面", "symbol_fids": ["f2"], "layer": "interface"},
            {"module_id": "helper-mod", "name": "助手", "responsibility": "辅", "symbol_fids": ["f3"], "layer": "interface"},
        ],
        "layers": [
            {"name": "core", "may_depend_on": []},
            {"name": "interface", "may_depend_on": ["core"]},
        ],
    },
    ensure_ascii=False,
)

# 全部容器不可执法：两层符号全落根级 .py / 连字符目录
ROOT_ONLY_STRUCTURE = json.dumps(
    {
        "modules": [
            {"module_id": "core-mod", "name": "核心", "responsibility": "算", "symbol_fids": ["f1"], "layer": "core"},
            {"module_id": "iface-mod", "name": "接口", "responsibility": "面", "symbol_fids": ["f2"], "layer": "interface"},
        ],
        "layers": [
            {"name": "core", "may_depend_on": []},
            {"name": "interface", "may_depend_on": ["core"]},
        ],
    },
    ensure_ascii=False,
)


def _add_symbol(repo: Path, fid: str, qualified: str, name: str, file_path: str):
    con = _con(repo)
    try:
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
            f" VALUES ('{fid}', 'p', '{qualified}', 'Function', '{name}', '{file_path}', 1, 2, 'h')"
        )
        con.commit()
    finally:
        con.close()


def test_run_partial_filter_mock(tmp_path, monkeypatch):
    """混入不可执法容器：契约保留、非法容器剔除并诚实上报。"""
    repo = _mk_repo(tmp_path, structure=MIXED_STRUCTURE)
    _add_symbol(repo, "f3", "root_helper.h", "h", "root_helper.py")
    (repo / "root_helper.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(s7_enforce, "find_import_linter", lambda: "fake-lint-imports")
    monkeypatch.setattr(s7_enforce, "_execute", _mock_exec(0, ""))
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["contracts"] == 1
    assert out["unenforced_containers"] == ["root_helper"]


def test_run_not_enforceable_all_containers_unenforceable(tmp_path, monkeypatch):
    """全部容器不可执法：不再误报 enforcer-failed，诚实分类 not-enforceable。"""
    repo = _mk_repo(tmp_path, structure=ROOT_ONLY_STRUCTURE)
    # 覆盖 _mk_repo 默认符号路径：两层全部落根级 .py / 连字符目录
    con = _con(repo)
    try:
        con.execute("UPDATE symbols SET file_path = 'root_helper.py', qualified_name = 'root_helper.a' WHERE fid = 'f1'")
        con.execute("UPDATE symbols SET file_path = 'bench-agent/run.py', qualified_name = 'bench_agent.b' WHERE fid = 'f2'")
        con.commit()
    finally:
        con.close()
    (repo / "root_helper.py").write_text("", encoding="utf-8")
    (repo / "bench-agent").mkdir()
    (repo / "bench-agent" / "run.py").write_text("", encoding="utf-8")
    # 即使执法器存在也不应被调用——过滤后已无契约
    monkeypatch.setattr(
        s7_enforce, "find_import_linter", lambda: pytest.fail("must not reach enforcer")
    )
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "not-enforceable"
    assert "all containers unenforceable" in out["reason"]
    assert out["contracts"] == 0
    assert out["unenforced_containers"] == ["bench-agent.run", "root_helper"]


def test_run_violation_mock(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    calls: list[dict] = []
    monkeypatch.setattr(s7_enforce, "find_import_linter", lambda: "fake-lint-imports")
    monkeypatch.setattr(s7_enforce, "_execute", _mock_exec(1, CANNED_BROKEN, calls))
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["contracts"] == 1
    assert out["kept"] == 0
    assert out["broken"] == 1
    assert out["violations"] == 1
    assert out["findings_written"] == 1
    assert out["anchored"] == 1
    assert calls and calls[0]["config"] == f"importlinter-{os.getpid()}.ini"
    assert calls[0]["cwd"] == str(repo)
    assert not (repo / ".vrp" / f"importlinter-{os.getpid()}.ini").exists()  # 运行后清理
    row = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT pathology, kind, source, anchor_fid, file_path, start_line, end_line, payload_json"
        " FROM findings"
    ).fetchone()
    assert row[0] == "P9"
    assert row[1] == "layer-violation"
    assert row[2] == "s7-enforce"
    assert row[3] == "f1"  # a() 覆盖违例 import 行
    assert row[4] == "pkgcore/s0.py"
    assert row[5] == 2 and row[6] == 2
    payload = json.loads(row[7])
    assert payload["source_layer"] == "core"
    assert payload["forbidden_layer"] == "interface"
    assert payload["importer"] == "pkgcore.s0"
    assert payload["imported"] == "pkgiface.cli"
    assert payload["line"] == 2
    assert payload["structure_status"] == "active"


def test_run_idempotent_mock(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    monkeypatch.setattr(s7_enforce, "find_import_linter", lambda: "fake-lint-imports")
    monkeypatch.setattr(s7_enforce, "_execute", _mock_exec(1, CANNED_BROKEN))
    con = _con(repo)
    try:
        first = s7_enforce.run(repo, con)
        second = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert first["findings_written"] == second["findings_written"] == 1
    count = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
    ).fetchone()[0]
    assert count == 1  # replace-all：不膨胀


def test_run_compliant_mock_clears_old_findings(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    con = _con(repo)
    con.execute(
        "INSERT INTO findings (pathology, kind, source, anchor_fid, payload_json)"
        " VALUES ('P9', 'layer-violation', 's7-enforce', 'f1', '{}')"
    )
    con.commit()
    con.close()
    monkeypatch.setattr(s7_enforce, "find_import_linter", lambda: "fake-lint-imports")
    monkeypatch.setattr(s7_enforce, "_execute", _mock_exec(0, "Contracts: 1 kept, 0 broken.\n"))
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["violations"] == 0
    assert out["kept"] == 1 and out["broken"] == 0
    count = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
    ).fetchone()[0]
    assert count == 0  # 合规重跑清掉旧违例


def test_run_enforcer_failed_keeps_old_findings(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    con = _con(repo)
    con.execute(
        "INSERT INTO findings (pathology, kind, source, anchor_fid, payload_json)"
        " VALUES ('P9', 'layer-violation', 's7-enforce', 'f1', '{}')"
    )
    con.commit()
    con.close()
    monkeypatch.setattr(s7_enforce, "find_import_linter", lambda: "fake-lint-imports")
    monkeypatch.setattr(s7_enforce, "_execute", _mock_exec(2, "usage error boom"))
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "enforcer-failed"
    assert "rc=2" in out["reason"]
    assert "boom" in out["stdout_tail"]
    count = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
    ).fetchone()[0]
    assert count == 1  # 执法器失败不误删既有记录


def test_run_timeout(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    monkeypatch.setattr(s7_enforce, "find_import_linter", lambda: "fake-lint-imports")
    monkeypatch.setattr(s7_enforce, "_execute", lambda bin_path, repo, config, timeout: None)
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con, timeout=7)
    finally:
        con.close()
    assert out["status"] == "enforcer-failed"
    assert "timed out after 7s" in out["reason"]
    assert not (repo / ".vrp" / f"importlinter-{os.getpid()}.ini").exists()


def test_execute_pins_pythonutf8_for_child(tmp_path, monkeypatch):
    """R6' agent 长跑实证（vrp 自仓）：中文 Windows 下 lint-imports 以 locale
    编码（GBK）读 UTF-8 的 importlinter.ini（契约名含中文）→ UnicodeDecodeError
    rc=1 且无 broken 块。child env 必须钉 PYTHONUTF8=1。
    R-AN 接缝移至 procs.run_tree（env 透传，dict 形状）。"""
    captured = {}

    def fake_tree(cmd, cwd=None, timeout=None, env=None):
        captured.update({"cmd": cmd, "env": env})
        return {"returncode": 0, "timed_out": False, "stdout": "Contracts: 1 kept, 0 broken.\n", "stderr": ""}

    monkeypatch.setattr(s7_enforce.procs, "run_tree", fake_tree)
    rc, out = s7_enforce._execute("lint-imports", tmp_path, tmp_path / "importlinter.ini", 60)
    assert rc == 0
    assert "kept" in out
    assert captured["env"]["PYTHONUTF8"] == "1"
    # tsa 冒烟实证：click 非 tty 下 80 列折行 → parse_broken 漏解析；必须钉大 COLUMNS
    assert captured["env"]["COLUMNS"] == "100000"


def test_execute_timeout_tree_killed_returns_none(tmp_path):
    """R-AN：lint-imports 超时（console-script 启动器直子→python 孙进程持管道，#84，
    MCP enforce 工具直调 run→_execute 活面）——树杀归 None（run 层 enforcer-failed
    诚实），墙钟即返（探针 pre-fix 15.1s vs 2s 预算的 7.5× 超支消除）。"""
    import sys
    import time as time_mod

    slow = tmp_path / "slow_lint_imports.py"
    slow.write_text("import time\ntime.sleep(90)\nprint('ok')\n", encoding="utf-8")
    if sys.platform == "win32":
        exe = tmp_path / "fake_lint_imports.cmd"
        exe.write_text(f'@"{sys.executable}" "{slow}" %*\n', encoding="utf-8")
    else:
        exe = tmp_path / "fake_lint_imports.sh"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{slow}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)

    start = time_mod.monotonic()
    assert s7_enforce._execute(str(exe), tmp_path, tmp_path / "importlinter.ini", 2) is None
    assert time_mod.monotonic() - start < 50, "tree-kill must return within kill-path budget 2+30+15s (#232); orphan-held pipe would hang to sleep(90)"


def test_cli_enforce_wiring(tmp_path, monkeypatch, capsys):
    repo = _mk_repo(tmp_path)
    monkeypatch.setattr(s7_enforce, "find_import_linter", lambda: "fake-lint-imports")
    monkeypatch.setattr(s7_enforce, "_execute", _mock_exec(1, CANNED_BROKEN))
    rc = cli.main(["enforce", str(repo), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["findings_written"] == 1


def test_cli_enforce_timeout_flag_accepted(tmp_path, monkeypatch, capsys):
    repo = _mk_repo(tmp_path)
    seen: list[int] = []

    def fake_exec(bin_path, repo, config, timeout):
        seen.append(timeout)
        return 0, "Contracts: 1 kept, 0 broken.\n"

    monkeypatch.setattr(s7_enforce, "find_import_linter", lambda: "fake-lint-imports")
    monkeypatch.setattr(s7_enforce, "_execute", fake_exec)
    rc = cli.main(["enforce", str(repo), "--timeout", "33", "--json"])
    assert rc == 0
    assert seen == [33]


# ---------------------------------------------------------------- R-Q ReDoS 回归


def test_rule_text_pair_semantics():
    """R-Q：_rule_text_pair 语义基线（与旧 _RULE_TEXT 单正则逐字对齐，探针 C1b 固化）。"""
    cases = [
        ("core 不许 import app", ("core", "app")),
        ("  core 不许 import app", ("core", "app")),
        ("api 层不能 import store", ("api 层", "store")),
        ("A must not import B", ("A", "B")),
        ("core 不许import app", ("core", "app")),
        ("a 不许 b 不能 import c", ("a 不许 b", "c")),  # 左先关键字缺 import → 次关键字
        ("a 不许 import b", ("a", "b")),  # 单字符 from
        ("a must  not import b", ("a", "b")),  # must\s+not 多空白
        ("a\nb 不许 import c", None),  # 组不跨行（旧 (.+?) 无 re.S）
        ("a 不许 import b\nc", None),
        ("a 禁止 import", None),  # to 空
        ("不许 import app", None),  # from 空
        ("a xport b", None),  # 无关键字
    ]
    for text, want in cases:
        assert s7_enforce._rule_text_pair(text) == want, text


def test_rule_text_pair_redos_near_miss_linear():
    """R-Q 回归：缺 import 近失配必须线性（旧 _RULE_TEXT 惰性组+\\s* O(M²) 空间串重扫）。

    旧模式实测（探针 C1a）：M=6000 → 380ms、4x 尺寸 29.4x 时间；M=60000 外推
    ~38s 挂起。线性实现 ~ms；10s 上限给旧二次行为留足红余量。
    """
    text = "a" * 32 + " " * 60000 + "must not "  # 关键字在但缺 import
    t0 = time.perf_counter()
    assert s7_enforce._rule_text_pair(text) is None
    assert time.perf_counter() - t0 < 10.0

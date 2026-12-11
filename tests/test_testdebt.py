"""X24（#277）：测试债排序测试——三层判定+开放公式（分量明细人可手算复验）。"""

from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

import pytest

from vrp import cli, testdebt

SCHEMA = """
CREATE TABLE symbols (
    fid TEXT NOT NULL, project TEXT, qualified_name TEXT, label TEXT,
    name TEXT, file_path TEXT, start_line INTEGER, end_line INTEGER,
    content_hash TEXT, properties_json TEXT, signature TEXT,
    return_type TEXT, param_count INTEGER);
CREATE TABLE edges (
    src_fid TEXT NOT NULL, dst_fid TEXT NOT NULL, type TEXT NOT NULL,
    evidence TEXT NOT NULL DEFAULT '', strategy TEXT, confidence REAL,
    line INTEGER, properties_json TEXT, resolution_label TEXT);
CREATE TABLE test_linkage (
    test_fid TEXT NOT NULL, target_fid TEXT NOT NULL, source TEXT,
    properties_json TEXT);
CREATE TABLE test_coverage (
    id INTEGER PRIMARY KEY, label TEXT NOT NULL, file_path TEXT NOT NULL,
    executed_lines_json TEXT NOT NULL, missing_lines_json TEXT NOT NULL,
    created_at TEXT);
CREATE TABLE co_changes (
    file_a TEXT NOT NULL, file_b TEXT NOT NULL, support INTEGER,
    changes_a INTEGER, changes_b INTEGER, confidence_ab REAL,
    confidence_ba REAL, first_co_change TEXT, last_co_change TEXT);
"""


def _mk_con() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA)
    return con


def _add_symbol(con, fid, qn, label="Function", path="a.py", start=10, end=20, props='{"complexity": 3}'):
    con.execute(
        "INSERT INTO symbols (fid, qualified_name, label, file_path, start_line, end_line, properties_json)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (fid, qn, label, path, start, end, props),
    )


def _add_cov(con, path, executed=(), missing=(), label="unlabeled"):
    con.execute(
        "INSERT INTO test_coverage (label, file_path, executed_lines_json, missing_lines_json, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (label, path, json.dumps(sorted(executed)), json.dumps(sorted(missing)), "2026-12-01T00:00:00"),
    )


def _add_cochange(con, a, b, ca, cb):
    con.execute(
        "INSERT INTO co_changes (file_a, file_b, support, changes_a, changes_b,"
        " confidence_ab, confidence_ba, first_co_change, last_co_change)"
        " VALUES (?, ?, 1, ?, ?, 0.5, 0.5, '2026-11-01T00:00:00', '2026-11-01T00:00:00')",
        (a, b, ca, cb),
    )


def _add_linkage(con, target_fid, test_fid="t0"):
    con.execute(
        "INSERT INTO test_linkage (test_fid, target_fid, source, properties_json)"
        " VALUES (?, ?, 'etl', '{}')",
        (test_fid, target_fid),
    )


def _add_edge(con, dst, n=1, src=None):
    for i in range(n):
        con.execute(
            "INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES (?, ?, 'CALLS', 'x')",
            (src or f"s{i}", dst),
        )


# ---- 公式手算锚定 ----


def test_risk_hand_computed():
    """chg=log1p(5)（co_changes MAX 派生）、cc=log1p(3)、deg=log1p(2)、
    span=log1p(11)——手算复验：公式开放可解释红线。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.fn")
    _add_cochange(con, "a.py", "b.py", 5, 9)
    _add_edge(con, "f1", n=2)
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    assert result["summary"]["candidates_total"] == 1
    e = result["items"][0]
    assert e["components"]["chg"] == pytest.approx(math.log1p(5), abs=1e-4)
    assert e["components"]["cc"] == pytest.approx(math.log1p(3), abs=1e-4)
    assert e["components"]["deg"] == pytest.approx(math.log1p(2), abs=1e-4)
    assert e["components"]["span"] == pytest.approx(math.log1p(11), abs=1e-4)
    expected = math.log1p(5) + 0.5 * math.log1p(3) + 0.5 * math.log1p(2) - 0.25 * math.log1p(11)
    assert e["risk"] == pytest.approx(expected, abs=1e-4)


def test_chg_max_across_pairs_and_missing_file_zero():
    """同文件多 pair 计数取 MAX；无 pair 文件 chg 诚实 0（低估局限面）。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.fn", path="a.py")
    _add_symbol(con, "f2", "mod.lonely", path="solo.py")
    _add_cochange(con, "a.py", "b.py", 3, 7)
    _add_cochange(con, "a.py", "c.py", 12, 2)
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    by_qn = {e["qualified_name"]: e for e in result["items"]}
    assert by_qn["mod.fn"]["chg"] == 12  # MAX(3, 12)——防御性 MAX
    assert by_qn["mod.lonely"]["chg"] == 0
    assert by_qn["mod.fn"]["components"]["chg"] > by_qn["mod.lonely"]["components"]["chg"]


def test_span_guard_and_cc_missing():
    """行序异常 span 诚实 0；complexity 缺失 cc=0 + cc_missing 计数（有键者不计）。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.bad", start=30, end=10, props='{"complexity": 2}')
    _add_symbol(con, "f2", "mod.nocc", props=None)
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    by_qn = {e["qualified_name"]: e for e in result["items"]}
    assert by_qn["mod.bad"]["components"]["span"] == 0.0  # end<start 不产生负成本
    assert by_qn["mod.bad"]["components"]["cc"] == pytest.approx(math.log1p(2), abs=1e-4)
    assert by_qn["mod.nocc"]["cc"] == 0
    assert by_qn["mod.nocc"]["components"]["cc"] == 0.0
    assert result["summary"]["counts"]["cc_missing"] == 1  # 仅 f2（props=None）


# ---- 三层测试判定 ----


def test_linked_excluded_from_ranking():
    """静态测试关联命中者排除出排序（计数不静默）。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.linked")
    _add_symbol(con, "f2", "mod.free")
    _add_linkage(con, "f1")
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    qns = [e["qualified_name"] for e in result["items"]]
    assert qns == ["mod.free"]
    assert result["summary"]["counts"]["linked_excluded"] == 1


def test_covered_excluded_even_without_linkage():
    """覆盖运行 body 命中 executed -> 实际执行过=非债（无论有无静态关联）。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.ran")                              # a.py，body (10, 20]
    _add_symbol(con, "f2", "mod.noran", path="b.py")               # 无覆盖记录
    _add_cov(con, "a.py", executed=[15], missing=[18])
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    qns = [e["qualified_name"] for e in result["items"]]
    assert qns == ["mod.noran"]
    assert result["summary"]["counts"]["covered_excluded"] == 1


def test_measured_untested_strong_signal():
    """覆盖记录在、body 无 executed 有 missing -> 入排序 + measured=True。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.skipped")
    _add_cov(con, "a.py", executed=[], missing=[15])
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    e = result["items"][0]
    assert e["measured"] is True
    assert result["summary"]["counts"]["measured_untested"] == 1


def test_unmeasured_default_face():
    """无覆盖记录（默认态）-> 入排序 + measured=False。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.plain")
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    assert result["items"][0]["measured"] is False
    assert result["summary"]["counts"]["unmeasured_untested"] == 1


def test_undetermined_counted_not_ranked():
    """覆盖记录在但 body 既无 executed 也无 missing 命中（def 行不算/单行
    符号）-> 诚实未定：计数不入排（testcov linked_undetermined 同哲学）。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.only_def_line")  # executed 仅 [10]=start_line，不计
    _add_cov(con, "a.py", executed=[10], missing=[])
    _add_symbol(con, "f2", "mod.single_line", start=5, end=5)  # body 空
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    assert result["summary"]["candidates_total"] == 0
    assert result["summary"]["counts"]["undetermined"] == 2
    assert result["items"] == []


def test_coverage_union_across_labels_executed_wins():
    """跨 label 并集：一批执行过一批缺——executed 判定先行=covered（问
    "有没有测过"不问"哪一批"）。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.union")
    _add_cov(con, "a.py", executed=[], missing=[15], label="run1")
    _add_cov(con, "a.py", executed=[15], missing=[], label="run2")
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    assert result["summary"]["candidates_total"] == 0
    assert result["summary"]["counts"]["covered_excluded"] == 1


def test_synthetic_and_empty_paths_excluded():
    """合成命名空间（<...>）与空 file_path 不入对象面（v_hotspots 同圈定）。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.synth", path="<python-builtins>")
    _add_symbol(con, "f2", "mod.nopath", path="")
    _add_symbol(con, "f3", "mod.real", path="a.py")
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    assert result["summary"]["candidates_total"] == 1
    assert result["items"][0]["qualified_name"] == "mod.real"


def test_test_file_symbols_excluded():
    """#278 消费噪音→#360 落地：测试文件符号（tests/ 段式+test_ 前缀+
    tests/conftest.py 三形态）不入排序；非测试同名面（vrp/testsig.py）
    不受累；计数诚实不静默。"""
    con = _mk_con()
    _add_symbol(con, "f1", "app.core.fn", path="app/core.py")
    _add_symbol(con, "f2", "app.tests.test_x.helper", path="tests/test_x.py")
    _add_symbol(con, "f3", "app.test_helper.util", path="test_helper.py")
    _add_symbol(con, "f4", "app.conftest.fixture", path="tests/conftest.py")
    _add_symbol(con, "f5", "vrp.testsig.is_test_path", path="vrp/testsig.py")
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    qns = [e["qualified_name"] for e in result["items"]]
    assert qns == ["app.core.fn", "vrp.testsig.is_test_path"]  # 排序 (-risk, qn)：全零分量平局 qn 升序
    assert result["summary"]["counts"]["test_file_excluded"] == 3
    assert result["summary"]["candidates_total"] == 2


def test_minified_asset_symbols_excluded():
    """#361 记档→#363 触发兑现：minified 压缩资产（*.min.js——vendored 库
    压缩产物）符号不入排序；负控：非 min 的 vendored 可读源码不受累；
    计数诚实不静默。"""
    con = _mk_con()
    _add_symbol(con, "f1", "app.core.fn", path="app/core.py")
    _add_symbol(con, "f2", "app.assets.echarts.min.y", path="app/assets/echarts.min.js")
    _add_symbol(con, "f3", "app.assets.echarts.min.E", path="app/assets/echarts.min.js", start=45, end=45)
    _add_symbol(con, "f4", "app.vendor.archify.main", path="app/vendor/archify/main.js")
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    qns = [e["qualified_name"] for e in result["items"]]
    # 排序 (-risk, qn)：f4 span 大沉底；minified 两席排除
    assert qns == ["app.core.fn", "app.vendor.archify.main"]
    assert result["summary"]["counts"]["minified_excluded"] == 2
    assert result["summary"]["candidates_total"] == 2


def test_build_config_symbols_excluded():
    """#363 记档→#365 触发兑现：pyproject.toml toml 键路径被 CBM 符号化
    为伪 "Function/Method/Class"——符号化伪影非代码不入排序；#367 触发
    扩面：Cargo.toml 同机制（work/rust-calc-probe 实录）同排；#370 触发
    扩面：setup.cfg 同机制（沙箱 work/setup-cfg-probe 白名单准入→
    CBM 符号化→testdebt 登榜实录）同排；负控一：子目录同名文件文件名
    判定非全路径；负控二：其他配置惯例文件（config.toml）不排——挂池
    待实录不预排；计数诚实不静默。"""
    con = _mk_con()
    _add_symbol(con, "f1", "app.core.fn", path="app/core.py")
    _add_symbol(con, "f2", "pkg.pyproject.project.scripts", path="pyproject.toml")
    _add_symbol(con, "f3", "pkg.pyproject.tool.setuptools", path="pyproject.toml", start=37, end=37)
    _add_symbol(con, "f4", "sub.pyproject.tool.pytest", path="sub/pyproject.toml")
    _add_symbol(con, "f5", "pkg.config.theme", path="config.toml")
    _add_symbol(con, "f6", "probe.Cargo.package", path="work/probe/Cargo.toml")
    _add_symbol(con, "f7", "pkg.setup.metadata", path="setup.cfg")
    _add_symbol(con, "f8", "pkg.setup.options", path="setup.cfg", start=6, end=6)
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    qns = [e["qualified_name"] for e in result["items"]]
    # config.toml 挂池不预排（仍是 candidate）；pyproject 三席+Cargo 一席+setup.cfg 两席伪符号排除
    assert qns == ["app.core.fn", "pkg.config.theme"]
    assert result["summary"]["counts"]["config_excluded"] == 6
    assert result["summary"]["candidates_total"] == 2


def test_non_code_labels_excluded():
    """Variable/Module/File 等非代码符号不入对象面（D1 圈定）。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.v", label="Variable")
    _add_symbol(con, "f2", "mod.m", label="Module")
    _add_symbol(con, "f3", "mod.fn", label="Method")
    _add_symbol(con, "f4", "mod.cls", label="Class")
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    assert {e["qualified_name"] for e in result["items"]} == {"mod.fn", "mod.cls"}


# ---- 权重解析面 ----


def test_parse_weights_none_uses_defaults():
    weights = testdebt.parse_weights(None)
    assert weights == {"chg": 1.0, "cc": 0.5, "deg": 0.5, "span": 0.25}


def test_parse_weights_partial_override_and_rejections():
    weights = testdebt.parse_weights('{"chg": 2.0}')
    assert weights["chg"] == 2.0
    assert weights["span"] == 0.25  # 未覆盖键走默认
    with pytest.raises(SystemExit, match="unknown weight key 'bogus'"):
        testdebt.parse_weights('{"bogus": 1.0}')
    with pytest.raises(SystemExit, match="not valid JSON"):
        testdebt.parse_weights("{oops")
    with pytest.raises(SystemExit, match="must be a JSON object"):
        testdebt.parse_weights("[1, 2]")
    with pytest.raises(SystemExit, match="must be a number"):
        testdebt.parse_weights('{"chg": "high"}')


def test_parse_weights_rejects_non_finite():
    """非有限权重诚实拒绝：Python json 扩展接受 NaN/Infinity/1e999 字面，
    放行会令 risk=nan/inf 且 --json stdout 输出 NaN/Infinity 非法 JSON
    字面（机读面契约破坏——#284 探针实锤：rc=0 + 'NaN' in stdout）。"""
    for raw in (
        '{"chg": NaN}',
        '{"chg": Infinity}',
        '{"chg": -Infinity}',
        '{"chg": 1e999}',
        '{"chg": -1e999}',
    ):
        with pytest.raises(SystemExit, match="must be finite"):
            testdebt.parse_weights(raw)


def test_parse_weights_rejects_huge_int():
    """巨 int（超 float 范围）诚实拒绝：401 位整数字面 float() 溢出，
    未防御时 OverflowError traceback 响亮崩溃（#284 探针实锤：rc=1）。"""
    big = '{"chg": ' + "1" + "0" * 400 + "}"
    with pytest.raises(SystemExit, match="out of float range"):
        testdebt.parse_weights(big)


# ---- 排序语义 ----


def test_order_risk_desc_and_qn_tiebreak():
    """risk 降序；零分量平局 qn 升序纯确定（复现性红线）。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.zzz")  # 全零分量
    _add_symbol(con, "f2", "mod.aaa")  # 全零分量——平局 qn 前置
    _add_symbol(con, "f3", "mod.hot", props='{"complexity": 9}')
    _add_cochange(con, "a.py", "b.py", 40, 1)
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    order = [e["qualified_name"] for e in result["items"]]
    assert order == ["mod.hot", "mod.aaa", "mod.zzz"]


def test_weights_change_order():
    """权重可配（开放面）：两符号仅 chg 不同——chg 归零后平局退化 qn 升序
    （cold 字典序前置），排序随权重动。"""
    con = _mk_con()
    _add_symbol(con, "f1", "mod.hot", path="a.py", props='{"complexity": 5}')
    _add_symbol(con, "f2", "mod.cold", path="cold.py", props='{"complexity": 5}')
    _add_cochange(con, "a.py", "b.py", 40, 1)
    default = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    zeroed = testdebt.rank_testdebt(con, {"chg": 0.0, "cc": 0.5, "deg": 0.5, "span": 0.25})
    assert [e["qualified_name"] for e in default["items"]] == ["mod.hot", "mod.cold"]
    assert [e["qualified_name"] for e in zeroed["items"]] == ["mod.cold", "mod.hot"]  # 平局 qn 升序


def test_deterministic_rerun():
    con = _mk_con()
    _add_symbol(con, "f1", "mod.fn", props='{"complexity": 4}')
    _add_edge(con, "f1", n=3)
    _add_cochange(con, "a.py", "b.py", 6, 2)
    w = dict(testdebt.DEFAULT_WEIGHTS)
    assert testdebt.rank_testdebt(con, w) == testdebt.rank_testdebt(con, w)


def test_empty_db_zero_candidates():
    con = _mk_con()
    result = testdebt.rank_testdebt(con, dict(testdebt.DEFAULT_WEIGHTS))
    assert result["summary"]["candidates_total"] == 0
    assert result["items"] == []


# ---- run/CLI 全链 ----


def _mk_repo_facts(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".vrp").mkdir(parents=True)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.executescript(SCHEMA)
    _add_symbol(con, "f1", "mod.hot", path="a.py", props='{"complexity": 9}')
    _add_symbol(con, "f2", "mod.linked", path="a.py")
    _add_linkage(con, "f2")
    _add_cochange(con, "a.py", "b.py", 20, 3)
    _add_edge(con, "f1", n=4)
    con.commit()
    con.close()
    return repo


def test_run_testdebt_end_to_end_and_limit(tmp_path):
    repo = _mk_repo_facts(tmp_path)
    result = testdebt.run_testdebt(repo, limit=0)
    assert result["shown"] == 0
    assert result["summary"]["candidates_total"] == 1  # 截断不撒谎
    assert result["summary"]["counts"]["linked_excluded"] == 1
    full = testdebt.run_testdebt(repo)
    assert full["shown"] == 1
    assert full["items"][0]["qualified_name"] == "mod.hot"
    assert full["summary"]["formula"] == "risk = 1.00*chg + 0.50*cc + 0.50*deg - 0.25*span"


def test_run_testdebt_missing_facts_exit(tmp_path):
    with pytest.raises(SystemExit, match="run 'vrp run' first"):
        testdebt.run_testdebt(tmp_path)


def test_render_text_shape(tmp_path):
    repo = _mk_repo_facts(tmp_path)
    result = testdebt.run_testdebt(repo)
    text = testdebt.render_text(result)
    assert "risk = 1.00*chg + 0.50*cc + 0.50*deg - 0.25*span" in text
    assert "candidates : 1 untested (measured 0 / unmeasured 1), showing 1" in text
    assert "excluded   : 0 in test files, 0 minified assets, 0 build config, 1 linked, 0 covered; undetermined 0; cc_missing 0" in text
    assert "[chg" in text and "deg" in text  # 分量明细在呈现面
    assert "limitation :" in text  # chg 低估局限注记不缺


def test_cli_testdebt_end_to_end(tmp_path, capsys):
    repo = _mk_repo_facts(tmp_path)
    rc = cli.main(["testdebt", str(repo), "--json"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["summary"]["candidates_total"] == 1
    assert out["items"][0]["measured"] is False
    # --weights 全链：chg/cc/deg 全归零只剩 span 罚分——mod.hot（11 行 span）沉底风险为负
    rc = cli.main(
        ["testdebt", str(repo), "--json", "--weights", '{"chg": 0.0, "cc": 0.0, "deg": 0.0}']
    )
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["items"][0]["risk"] < 0  # span 罚分裸露：-0.25*log1p(11)


def test_cli_parser_accepts_testdebt():
    parser = cli.build_parser()
    args = parser.parse_args(["testdebt", "some/repo", "--json", "--limit", "5"])
    assert args.repo == "some/repo"
    assert args.json and args.limit == 5 and args.weights is None

"""X24（#277）：测试债排序 vrp testdebt——"哪些没测试的代码最值得先补测试"。

三现有面交叉空白（设计稿-X24 §1）：hotspots=chg×cc（无测试维度）、
testcov=五桶对账（清单非排序）、score=finding 优先级（对象不同）——
"untested 代码 × 风险"的排序无人回答。本模块补此面：

对象=symbols 中 label ∈ {Function, Method, Class}、file_path 非空且
非合成命名空间（`<`/`>` 前缀，v_hotspots 同圈定）的代码符号；**测试文件
符号整体排除**（testsig.is_test_path 单一真源——测试函数/夹具自身非
"待补测试"对象；#278 消费面噪音实录→#360 落地）；**minified 压缩资产
排除**（*.min.js——vendored 库压缩产物非人读产品代码，"补测试"无对象；
#361 记档→#363 消费实录 top10 中 7 席 echarts.min.js 单字母符号触发）；
**构建配置伪符号排除**（pyproject.toml——CBM 将 toml 键路径符号化为
"Function/Method/Class" 是符号化伪影非代码，"补测试"无对象；#363 记档
→#365 消费实录 top20 中 8 席 pyproject 键伪符号触发；Cargo.toml 等其他
配置惯例文件同机制挂池待实录）；**排除** test_linkage 静态关联命中者
（linked——已有测试面，写更多测试优先级低；假关联精化是 testcov 的活，
两命令交叉引用出全貌）。

测试判定（三层，强度递进诚实；testcov._body_hit 复用——body 区间
(start_line, end_line] 命中检测，def 行不计，零新轮子）：
  linked              test_linkage.target_fid 命中 -> 排除（计数）
  covered             test_coverage 已导入且 body 命中 executed -> 排除
                      （实际执行过=非债，无论有无静态关联）
  measured-untested   test_coverage 已导入、body 无 executed 命中但有
                      missing 命中 -> 入排序 + measured: true（强信号：
                      覆盖运行量过、body 确未执行）
  unmeasured-untested 无覆盖记录（默认态——未导入 coverage.py 报告的仓
                      全体走此面）-> 入排序 + measured: false
  undetermined        覆盖记录在但 body 既无 executed 也无 missing 命中
                      （单行符号/行漂移/全 excluded）-> 单列计数不入排
                      （诚实未定不猜——testcov linked_undetermined 同哲学）

coverage 语义：test_coverage 跨 label 并集（executed/missing 各自 union，
executed 判定先行——任一运行执行过即 covered；label=运行批次，测试债
问"有没有测过"不问"哪一批测的"）。

开放公式（scoring.py 承型——分量明细 components 逐项输出人可手算复验，
--weights JSON 覆盖默认，未知键诚实拒绝）：
  chg  = log1p(文件变更计数)  —— co_changes.changes_a/b 派生（pair 表
         MAX 语义）；**局限诚实注记**：co_changes 只记共变对，恒单文件
         独改的文件不入表 -> chg 记 0（低估不撒谎，cochange.mine 语义
         使然，非本面可治）
  cc   = log1p(符号复杂度)    —— symbols.properties_json.complexity
         （CBM/ETL 已落库）；缺失/非 int -> 分量 0 + cc_missing 计数
  deg  = log1p(符号入度)      —— edges dst 计数（scoring._indegrees 同源）
  span = log1p(end_line - start_line + 1) —— 行面（修复成本 proxy，分母）

  risk = w_chg*chg + w_cc*cc + w_deg*deg - w_span*span
  默认 {chg: 1.0, cc: 0.5, deg: 0.5, span: 0.25}（chg 主驱动=Tornhill
  hotspot 定义承型；span 分母取负=scoring 同裁决）。

确定性（复现性红线）：纯读——ro_connect 只读、同 facts.db 同输出；
排序 (-risk, qualified_name) 平局 qn 升序纯确定；round(risk, 4) 仅
展示面。rc 恒 0（度量非门禁——golden/pitindex 同口径，红面归测试 pin）。
"""

from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

from . import dbpath, testsig
from .testcov import _body_hit

DEFAULT_LIMIT = 50
WEIGHT_KEYS = ("chg", "cc", "deg", "span")
DEFAULT_WEIGHTS = {"chg": 1.0, "cc": 0.5, "deg": 0.5, "span": 0.25}
_CODE_LABELS = ("Function", "Method", "Class")

_COVERED_NOTE = (
    "chg derived from co_changes pairs - files that always changed alone are "
    "absent (chg=0 undercount, honest); cc from symbols.properties_json.complexity"
)


def parse_weights(raw: str | None) -> dict[str, float]:
    """--weights JSON 解析：未知键/非有限值（NaN/Infinity/巨 int 溢出）诚实
    拒绝（防 typo 或非标 JSON 静默走默认或污染 --json 输出面）；None=默认。"""
    if raw is None:
        return dict(DEFAULT_WEIGHTS)
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise SystemExit(f"--weights is not valid JSON: {exc}")
    if not isinstance(data, dict):
        raise SystemExit("--weights must be a JSON object like '{\"chg\": 2.0}'")
    for key in data:
        if key not in WEIGHT_KEYS:
            raise SystemExit(f"unknown weight key '{key}' - valid keys: {', '.join(WEIGHT_KEYS)}")
        if not isinstance(data[key], (int, float)) or isinstance(data[key], bool):
            raise SystemExit(f"weight '{key}' must be a number")
    weights = dict(DEFAULT_WEIGHTS)
    for key in data:
        try:
            val = float(data[key])
        except OverflowError:
            raise SystemExit(f"weight '{key}' is out of float range - use a finite number")
        if not math.isfinite(val):
            raise SystemExit(f"weight '{key}' must be finite (NaN/Infinity rejected)")
        weights[key] = val
    return weights


def _is_minified(path: str) -> bool:
    """minified 压缩资产判定：*.min.js（业界惯例标记——vendored 库压缩
    产物非人读产品代码，"补测试"无对象；#361 记档→#363 消费实录 top10
    中 7 席 echarts.min.js 单字母符号触发）。"""
    return path.endswith(".min.js")


def _is_build_config(path: str) -> bool:
    """构建配置伪符号判定：pyproject.toml（PEP 518/621 固定文件名）/
    Cargo.toml（Rust 构建惯例文件名）/setup.cfg（setuptools 惯例）——
    CBM 将 toml/ini 键路径符号化为 "Function/Method/Class" 是符号化
    伪影非代码，"补测试"无对象；#363 记档 pyproject 键伪符号 4 席→
    #365 消费实录 top20 中 8 席触发排除（pyproject.toml）；#365 记档
    Cargo.toml 同机制挂池→#367 消费实录 work/rust-calc-probe 两席
    （Cargo.lib/Cargo.package）触发扩面（Cargo.toml）；#365 记档
    setup.cfg 同机制挂池→#370 模拟触发实录（沙箱 work/setup-cfg-probe
    白名单准入→CBM 符号化 setup.metadata/setup.options Class+键
    Variable→testdebt 登榜 2 席）触发扩面（setup.cfg）。准入闸实录：
    work/* 默认 gitignore，沙箱须显式白名单（.gitignore `!work/<名>/`）
    才进 CBM/facts 全链。其余配置惯例文件同机制——挂池待实录再扩，
    不预排。"""
    return path.rsplit("/", 1)[-1] in ("pyproject.toml", "Cargo.toml", "setup.cfg")


def _file_chg(con: sqlite3.Connection) -> dict[str, int]:
    """co_changes 派生 per-file 变更计数：pair 表 MAX(changes_a/changes_b)——
    同文件在多 pair 中携带的自身计数取最大（挖矿单遍语义，逐 pair 一致；
    防御性 MAX 兼容未来挖矿变更）。"""
    chg: dict[str, int] = {}
    for file_a, file_b, changes_a, changes_b in con.execute(
        "SELECT file_a, file_b, changes_a, changes_b FROM co_changes"
    ).fetchall():
        for path, count in ((file_a, changes_a), (file_b, changes_b)):
            key = (path or "").replace("\\", "/")
            if key and isinstance(count, int) and count > chg.get(key, 0):
                chg[key] = count
    return chg


def _indegrees(con: sqlite3.Connection) -> dict[str, int]:
    """符号入度单遍预取（edges 25 万边级大仓一次 GROUP BY，勿 N+1——
    scoring._indegrees 同型）。"""
    return {dst: count for dst, count in con.execute(
        "SELECT dst_fid, COUNT(*) FROM edges GROUP BY dst_fid"
    ).fetchall()}


def _coverage_union(con: sqlite3.Connection) -> dict[str, tuple[list[int], list[int]]]:
    """test_coverage 跨 label 并集：executed/missing 各自 union 后排序
    （_body_hit bisect 需有序）；无记录文件缺席（get 默认 (None, None) 语义
    由调用方处理）。"""
    executed: dict[str, set[int]] = {}
    missing: dict[str, set[int]] = {}
    for path, exec_json, miss_json in con.execute(
        "SELECT file_path, executed_lines_json, missing_lines_json FROM test_coverage"
    ).fetchall():
        key = (path or "").replace("\\", "/")
        if not key:
            continue
        try:
            exec_lines = json.loads(exec_json) if exec_json else []
            miss_lines = json.loads(miss_json) if miss_json else []
        except ValueError:
            continue
        if not isinstance(exec_lines, list) or not isinstance(miss_lines, list):
            continue
        executed.setdefault(key, set()).update(
            n for n in exec_lines if isinstance(n, int) and not isinstance(n, bool)
        )
        missing.setdefault(key, set()).update(
            n for n in miss_lines if isinstance(n, int) and not isinstance(n, bool)
        )
    return {
        key: (sorted(executed.get(key, ())), sorted(missing.get(key, ())))
        for key in sorted(set(executed) | set(missing))
    }


def _symbol_cc(raw_props: str | None) -> tuple[int, bool]:
    """properties_json.complexity 解析（R-AD：loads 消费必 isinstance）：
    返回 (cc, ok)——缺失/非 dict/非非负 int -> (0, False) 入 cc_missing。"""
    if not raw_props:
        return 0, False
    try:
        data = json.loads(raw_props)
    except ValueError:
        return 0, False
    if not isinstance(data, dict):
        return 0, False
    val = data.get("complexity")
    if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
        return val, True
    return 0, False


def formula_text(weights: dict[str, float]) -> str:
    """公式行随权重实时渲染（人读面第一行——开放可解释的入口）。"""
    return (
        f"risk = {weights['chg']:.2f}*chg"
        f" + {weights['cc']:.2f}*cc"
        f" + {weights['deg']:.2f}*deg"
        f" - {weights['span']:.2f}*span"
    )


def rank_testdebt(con: sqlite3.Connection, weights: dict[str, float]) -> dict:
    """排序视图：只读；对象圈定+三层测试判定+开放公式；排序 (-risk, qn)
    平局 qn 升序纯确定（复现性红线）。"""
    chg = _file_chg(con)
    indegrees = _indegrees(con)
    coverage = _coverage_union(con)
    linked = {
        row[0] for row in con.execute("SELECT DISTINCT target_fid FROM test_linkage").fetchall()
    }
    counts = {
        "test_file_excluded": 0,
        "minified_excluded": 0,
        "config_excluded": 0,
        "linked_excluded": 0,
        "covered_excluded": 0,
        "undetermined": 0,
        "measured_untested": 0,
        "unmeasured_untested": 0,
        "cc_missing": 0,
    }
    items: list[dict] = []
    for fid, qn, label, raw_path, start, end, props in con.execute(
        "SELECT fid, qualified_name, label, file_path, start_line, end_line,"
        " properties_json FROM symbols"
        " WHERE label IN ('Function', 'Method', 'Class') ORDER BY fid"
    ).fetchall():
        path = (raw_path or "").replace("\\", "/")
        if not path or path.startswith(("<", ">")):
            continue
        if testsig.is_test_path(path):
            # 测试文件符号非"待补测试"对象（测试函数/夹具自身不入债面——
            # #278 消费噪音实录→#360 落地：自仓 57.8% 代码符号为测试路径，
            # top18 中 6 席夹具挤占真实产品债排名）。
            counts["test_file_excluded"] += 1
            continue
        if _is_minified(path):
            # minified 压缩资产（*.min.js）非"待补测试"对象——vendored 库
            # 压缩产物非人读产品代码（#363：echarts.min.js 单字母符号噪音
            # 反客为主登顶 top10 后排除）。
            counts["minified_excluded"] += 1
            continue
        if _is_build_config(path):
            # 构建配置伪符号（pyproject.toml toml 键路径被 CBM 符号化）非
            # "待补测试"对象——符号化伪影非代码（#365：top20 中 8 席
            # pyproject 键伪符号挤占真实产品债排名后排除）。
            counts["config_excluded"] += 1
            continue
        if fid in linked:
            counts["linked_excluded"] += 1
            continue
        exec_lines, miss_lines = coverage.get(path, (None, None))
        measured = exec_lines is not None
        if measured:
            if _body_hit(exec_lines, start, end):
                counts["covered_excluded"] += 1
                continue
            if not _body_hit(miss_lines, start, end):
                counts["undetermined"] += 1
                continue
        cc, cc_ok = _symbol_cc(props)
        if not cc_ok:
            counts["cc_missing"] += 1
        file_chg = chg.get(path, 0)
        fan_in = indegrees.get(fid, 0)
        if start is not None and end is not None and end >= start:
            span = end - start + 1
        else:
            span = 0
        c_chg = math.log1p(file_chg)
        c_cc = math.log1p(cc)
        c_deg = math.log1p(fan_in)
        c_span = math.log1p(span)
        risk = (
            weights["chg"] * c_chg
            + weights["cc"] * c_cc
            + weights["deg"] * c_deg
            - weights["span"] * c_span
        )
        items.append(
            {
                "qualified_name": qn,
                "label": label,
                "file_path": path,
                "start_line": start,
                "end_line": end,
                "chg": file_chg,
                "cc": cc,
                "fan_in": fan_in,
                "span": span,
                "measured": measured,
                "risk": round(risk, 4),
                "components": {
                    "chg": round(c_chg, 4),
                    "cc": round(c_cc, 4),
                    "deg": round(c_deg, 4),
                    "span": round(c_span, 4),
                },
            }
        )
        if measured:
            counts["measured_untested"] += 1
        else:
            counts["unmeasured_untested"] += 1
    items.sort(key=lambda e: (-e["risk"], e["qualified_name"]))
    return {
        "summary": {
            "formula": formula_text(weights),
            "weights": dict(weights),
            "candidates_total": len(items),
            "counts": counts,
            "limitation": _COVERED_NOTE,
        },
        "items": items,
    }


def run_testdebt(
    repo: Path, limit: int = DEFAULT_LIMIT, weights: dict[str, float] | None = None
) -> dict:
    """`vrp testdebt` 只读入口：facts.db 缺失诚实 SystemExit；limit 截断
    展示面（summary.candidates_total 恒为真总数——截断不撒谎，scoring 同哲学）。"""
    if weights is None:
        weights = dict(DEFAULT_WEIGHTS)
    repo = Path(repo).resolve()
    facts_path = repo / ".vrp" / "facts.db"
    if not facts_path.exists():
        raise SystemExit(f"facts.db missing - run 'vrp run' first: {facts_path}")
    con = dbpath.ro_connect(facts_path)
    try:
        ranked = rank_testdebt(con, weights)
    finally:
        con.close()
    shown = ranked["items"][: max(limit, 0)]
    return {
        "repo": str(repo),
        "summary": ranked["summary"],
        "limit": limit,
        "shown": len(shown),
        "items": shown,
    }


def render_text(result: dict) -> str:
    """人读呈现（chrome 英文，惯例同报告链；首行公式=可解释入口）。"""
    s = result["summary"]
    c = s["counts"]
    lines = [f"vrp testdebt - {Path(result['repo']).name}"]
    lines.append(f"  formula    : {s['formula']}")
    lines.append(
        f"  candidates : {s['candidates_total']} untested"
        f" (measured {c['measured_untested']} / unmeasured {c['unmeasured_untested']}),"
        f" showing {result['shown']}"
    )
    lines.append(
        f"  excluded   : {c['test_file_excluded']} in test files,"
        f" {c['minified_excluded']} minified assets,"
        f" {c['config_excluded']} build config,"
        f" {c['linked_excluded']} linked,"
        f" {c['covered_excluded']} covered;"
        f" undetermined {c['undetermined']}; cc_missing {c['cc_missing']}"
    )
    lines.append(f"  limitation : {s['limitation']}")
    for e in result["items"]:
        loc = e["file_path"] or "-"
        if e["start_line"]:
            loc += f":{e['start_line']}"
        flag = " measured" if e["measured"] else ""
        comp = e["components"]
        lines.append(
            f"  {e['risk']:7.4f}  {e['qualified_name']}  {loc}{flag}"
            f"  [chg {comp['chg']} cc {comp['cc']} deg {comp['deg']} span {comp['span']}]"
        )
    return "\n".join(lines)

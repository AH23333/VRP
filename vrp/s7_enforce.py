"""S7 架构规则固化（构想v7 §4）：AI 理解，工具执法。

curate 入库的 structure（modules/layers/rules）→ import-linter 配置生成 →
lint-imports 执行（cwd=repo）→ Broken contracts 解析 → 违例 = P9 findings
（kind='layer-violation'，source='s7-enforce'，幂等 replace-all）→ dossier
侧进 AI 重构目标。

十二引擎 → 十三引擎 → 十四引擎 → 十五引擎 → 十六引擎 → 十七引擎 → 十八引擎 → 十九引擎 → 二十引擎 → 二十一引擎：本模块 Python 路径（import-linter 2.15，pip 全局；
VRP_IMPORT_LINTER_BIN 覆盖）；TS/JS 路径见 s7_enforce_ts.py（dependency-cruiser
18 沙箱，work/dep-cruise-probe）；Go 路径见 s7_enforce_go.py（go list -e -json）；
Rust 路径见 s7_enforce_rs.py（内置源级 use 树解析）；Java 路径见
s7_enforce_java.py（内置源级 package/import 解析）；C# 路径见
s7_enforce_cs.py（内置源级 namespace/using 解析）；Kotlin 路径见
s7_enforce_kt.py（内置源级 package/import 解析）；C/C++ 路径见
s7_enforce_c.py（内置源级 #include 解析，目录容器）；PHP 路径见
s7_enforce_php.py（内置源级 namespace/use 解析）；Scala 路径见
s7_enforce_scala.py（内置源级 package/import 解析）；Ruby 路径见
s7_enforce_ruby.py（内置源级 module/require 解析）；Dart 路径见
s7_enforce_dart.py（内置源级 import URI 解析，文件容器）；Swift 路径见
s7_enforce_swift.py（内置源级 import 解析 + Package.swift targets 权威清单）；
Zig 路径见 s7_enforce_zig.py（内置源级 @import 解析，文件容器）；
Lua 路径见 s7_enforce_lua.py（内置源级 require 解析，文件容器）；
ObjC 路径见 s7_enforce_objc.py（内置源级 #import 解析，目录容器——
.h 与 C 引擎共享，.m/.mm 在仓且无 .c 源文件时归 objc 引擎）；
Perl 路径见 s7_enforce_perl.py（内置源级 package/use 解析，包容器——
CBM Perl 零 IMPORTS 边，依赖边全自扫）；
Erlang 路径见 s7_enforce_erlang.py（内置源级 module/远程调用解析，模块容器——
CBM Erlang 跨模块零 IMPORTS 边，依赖边全自扫）；
R 路径见 s7_enforce_r.py（内置源级 source/包引用解析，包目录容器——
DESCRIPTION 权威；CBM R IMPORTS/CALLS 边行号不可信，锚定自扫）；
Clojure 路径见 s7_enforce_clj.py（内置源级 ns/require 解析，命名空间容器——
CBM Clojure IMPORTS 边 File→File 行号不可信，锚定自扫）；
OCaml 路径见 s7_enforce_ocaml.py（内置源级 module/open 解析，编译单元文件容器——
CBM OCaml 零 IMPORTS 边，依赖边全自扫）。
run() 按语言路由：
.py 容器 → Python；.ts/.tsx/.js/.jsx/.mjs/.cjs 目录前缀 → TS 引擎；.go 容器
→ Go 引擎；.rs 符号 → Rust 引擎；.java 符号 → Java 引擎；.cs 符号 →
C# 引擎；.kt 符号 → Kotlin 引擎；.c/.cc/.cpp/.h 等符号 → C/C++ 引擎（.h 归属：.m/.mm 在仓且无 .c 源
文件时归 ObjC 引擎）；.m/.mm 符号 → ObjC 引擎；
.php 符号 → PHP 引擎；.scala 符号 → Scala 引擎；.rb 符号 → Ruby 引擎；
.dart 符号 → Dart 引擎；.swift 符号 → Swift 引擎；.zig 符号 → Zig 引擎；
.lua 符号 → Lua 引擎；.pl/.pm/.t 符号 → Perl 引擎；.erl 符号 → Erlang 引擎；.R 符号 → R 引擎；.clj/.cljc 符号 → Clojure 引擎；.ml/.mli 符号 → OCaml 引擎；混语言分治（C7）：langs>1 时逐语言引擎并跑（分治入口单次清场+各引擎只插不删），跨语言边只入 result 不写 findings，status 聚合（全 ok→ok/全同态→该态/否则 partial）。

探针事实（work/probe_r4_importlinter.py + probe_r4_forbidden.py，2026-11-05）：
- rc 0=kept / 1=broken；rc 1 且 stdout 无 "Broken contracts" 块 = 配置/环境
  错误 → enforcer-failed（不能当违例）
- broken 块格式：契约名行 + 破折线 + "desc:"（以冒号结尾）+ "- importer -> imported (l.N)"；
  同一条链聚合组/明细组各列一次 + 描述行 ~70 字符折行（tsa dogfood 实证）→
  parse_broken 按 (importer, imported, line) 去重保首、"is not allowed to
  import" 片段跳过
- forbidden 契约容器可为文件级模块（pkg.mod）；契约 name 可中文
- 层 DAG：每对不允许的 (A,B) 生成一条 forbidden 契约（覆盖线性栈与任意 DAG）；
  rules[]：from_layer/to_layer 或 "X 不许 import Y"（X/Y=层名）文本模式映射为
  同型契约；映射不出的规则进 unenforced_rules 诚实清单
- unenforced_layers 三类无执法层并集去重排序（build_contracts，二十引擎共用）：
  被模块引用但无容器的层 / layers[] 声明但无模块引用的层 / 被模块引用但
  layers[] 未声明的层（笔误/漏声明——只上报，绝不猜测生成契约）
- 容器推导：module.symbol_fids → symbols.file_path → 点分模块名
  （strip .py、/→.、__init__.py→父包名；非 .py 跳过）
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
from pathlib import Path

from . import curate as curate_mod
from . import procs

CONF_TMPL = ".vrp/importlinter-{pid}.ini"  # pid 隔离：并发 run 互踩防线（同 facts.db.tmp-<pid> 原子写先例）
FINDINGS_SOURCE = "s7-enforce"
PATHOLOGY = "P9"
KIND = "layer-violation"
DEFAULT_TIMEOUT = 600

_RULE_KEYWORDS = re.compile(r"不许|不能|禁止|must\s+not")
_STATS = re.compile(r"Contracts:\s+(\d+)\s+kept,\s+(\d+)\s+broken")
_VIOLATION = re.compile(r"^-\s+(\S+)\s+->\s+(\S+)\s+\(l\.(\d+)[^)]*\)$")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def find_import_linter() -> str | None:
    import os

    env = os.environ.get("VRP_IMPORT_LINTER_BIN")
    if env and Path(env).is_file():
        return env
    return shutil.which("lint-imports")


def _dotted(file_path: str) -> str | None:
    """相对文件路径 → 点分模块名；非 .py / 顶层 __init__.py → None。"""
    p = file_path.replace("\\", "/")
    if p == "__init__.py":
        return None  # 仓根 __init__.py 无点分模块名
    if p.endswith("/__init__.py"):
        p = p[: -len("/__init__.py")]
    elif p.endswith(".py"):
        p = p[:-3]
    else:
        return None
    if not p or p.endswith("/") or p.startswith("."):
        return None
    return p.replace("/", ".")


def _dotted_to_paths(dotted: str) -> list[str]:
    """点分模块名 → 候选相对路径（pkg → pkg/__init__.py 优先，pkg.py 兜底）。"""
    slashed = dotted.replace(".", "/")
    return [f"{slashed}/__init__.py", f"{slashed}.py"]


def derive_containers(con: sqlite3.Connection, payload: dict) -> dict:
    """module_id → 排序去重的 .py 容器点分名；非 .py 文件计入 extensions 观测。"""
    fids_by_module: dict[str, list[str]] = {}
    for mod in payload.get("modules", []):
        if isinstance(mod, dict) and isinstance(mod.get("module_id"), str):
            fids_by_module[mod["module_id"]] = [
                f for f in mod.get("symbol_fids", []) if isinstance(f, str)
            ]
    fid_to_modules: dict[str, set[str]] = {}
    for mid, fids in fids_by_module.items():
        for f in fids:
            fid_to_modules.setdefault(f, set()).add(mid)
    containers: dict[str, set[str]] = {mid: set() for mid in fids_by_module}
    extensions: set[str] = set()
    all_fids = list(fid_to_modules)
    for i in range(0, len(all_fids), 500):
        chunk = all_fids[i : i + 500]
        rows = con.execute(
            "SELECT fid, file_path FROM symbols WHERE fid IN ({})".format(",".join("?" * len(chunk))),
            chunk,
        ).fetchall()
        for fid, file_path in rows:
            name = _dotted(file_path or "")
            if name is None:
                ext = Path(file_path or "").suffix
                if ext:
                    extensions.add(ext)
                continue
            for mid in fid_to_modules[fid]:
                containers[mid].add(name)
    return {
        "containers": {mid: sorted(names) for mid, names in containers.items()},
        "extensions": sorted(extensions),
    }


def _layer_map(payload: dict, containers: dict[str, list[str]]) -> dict[str, list[str]]:
    """层名 → 该层全部模块的容器并集。"""
    layer_names: dict[str, list[str]] = {}
    for mod in payload.get("modules", []):
        if not isinstance(mod, dict):
            continue
        layer = mod.get("layer")
        mid = mod.get("module_id")
        if isinstance(layer, str) and isinstance(mid, str):
            layer_names.setdefault(layer, []).extend(containers.get(mid, []))
    return {name: sorted(set(mods)) for name, mods in layer_names.items()}


def _forbidden_pairs(payload: dict) -> list[tuple[str, str]]:
    """层 DAG：may_depend_on 之外的每一对 (A,B)（A≠B）不允许。"""
    deps: dict[str, list[str]] = {}
    for layer in payload.get("layers", []):
        if isinstance(layer, dict) and isinstance(layer.get("name"), str):
            may = layer.get("may_depend_on", [])
            deps[layer["name"]] = [m for m in may if isinstance(m, str)]
    names = list(deps)
    pairs = [
        (a, b)
        for a in names
        for b in names
        if a != b and b not in deps[a]
    ]
    return sorted(pairs)


def _rule_text_pair(text: str) -> tuple[str, str] | None:
    """规则文本 → (from_layer, to_layer)；不可解析 → None。

    语义与旧单正则 _RULE_TEXT（^\\s*(.+?)\\s*(?:不许|不能|禁止|must\\s+not)\\s*
    import\\s*(.+?)\\s*$）逐字保留：最早可用关键字切分（关键字后须字面
    import）、两组剥首尾空白、组非空且不跨行（旧 (.+?) 无 re.S）。

    R-Q：旧惰性组+\\s* 形状在缺 import 近失配上 O(M²)（惰性组逐位前进 →
    \\s* 贪吃 M 空格 → 下游失配 → \\s* 逐位退回 → 重扫；possessive 只消除
    退回重试不消除逐位重扫，治不了本形状）——关键字 finditer（线性）+
    字符串切分等价替换。
    """
    for m in _RULE_KEYWORDS.finditer(text):
        after = text[m.end():]
        j = 0
        while j < len(after) and after[j].isspace():
            j += 1
        if not after.startswith("import", j):
            continue
        frm = text[:m.start()].strip()
        to = after[j + len("import"):].strip()
        if not frm or "\n" in frm or not to or "\n" in to:
            continue
        return frm, to
    return None


def _rule_pair(rule: dict, layer_names: set[str]) -> tuple[str, str] | None:
    """rule 对象 → (from_layer, to_layer)；from/to 字段优先，文本模式兜底。"""
    a, b = rule.get("from_layer"), rule.get("to_layer")
    if isinstance(a, str) and isinstance(b, str) and a in layer_names and b in layer_names:
        return a, b
    text = rule.get("rule")
    if not isinstance(text, str):
        return None
    pair = _rule_text_pair(text)
    if pair and pair[0] in layer_names and pair[1] in layer_names:
        return pair
    return None


def build_contracts(payload: dict, containers: dict[str, list[str]]) -> dict:
    """层 DAG 对 + 可映射 rules → forbidden 契约（按 (from,to) 去重排序）。

    unenforced_layers 诚实上报三类无执法层（并集去重排序）：
    1. 被模块引用但无容器的层（旧有口径）；
    2. layers[] 已声明但无任何模块引用的层——不产生任何契约，静默即漏洞；
    3. 被模块引用但 layers[] 未声明的层（笔误/漏声明）——may_depend_on
       未知，只上报、绝不猜测生成契约（杜绝编造违例）。
    """
    layer_mods = _layer_map(payload, containers)
    layer_names = {layer["name"] for layer in payload.get("layers", []) if isinstance(layer, dict) and isinstance(layer.get("name"), str)}
    pairs = set(_forbidden_pairs(payload))
    unenforced_rules: list[str] = []
    rules = payload.get("rules") or []
    if isinstance(rules, list):
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            pair = _rule_pair(rule, layer_names)
            if pair is None:
                text = rule.get("rule")
                unenforced_rules.append(text if isinstance(text, str) else repr(rule))
            else:
                pairs.add(pair)
    contracts = []
    used_layers = set(layer_mods)
    unenforced_layers = sorted(
        {name for name, mods in layer_mods.items() if not mods}
        | (layer_names - used_layers)
        | (used_layers - layer_names)
    )
    for a, b in sorted(pairs):
        source = layer_mods.get(a, [])
        forbidden = layer_mods.get(b, [])
        if not source or not forbidden:
            continue
        contracts.append(
            {
                "id": f"layer-{a}-{b}",
                "name": f"layer: {a} must not import {b}",
                "source_layer": a,
                "forbidden_layer": b,
                "source_modules": source,
                "forbidden_modules": forbidden,
            }
        )
    return {"contracts": contracts, "unenforced_rules": unenforced_rules, "unenforced_layers": unenforced_layers}


def _enforceable_container(repo: Path, dotted: str) -> bool:
    """容器可被 import-linter 执法判定（真实冒烟实证）：

    root_packages 必须是可导入的包——顶层组件必须是目录（根级 .py 模块如
    _verify_workflow_structure_helpers.py 会让 lint-imports 直接 config error
    "'X' is a module, not a package"）；连字符目录（benchmarks/agent-tasks/）
    不是合法标识符组件，同样不可执法。无 __init__.py 的顶层目录是命名空间包，
    import-linter 可正常执法，不做剔除。
    """
    parts = dotted.split(".")
    if not all(_IDENT.match(p) for p in parts):
        return False
    return (repo / parts[0]).is_dir()


def _filter_contracts(
    repo: Path, contracts: list[dict]
) -> tuple[list[dict], list[str]]:
    """契约过滤：source/forbidden 各自剔除不可执法容器，单侧清空的契约丢弃。

    返回 (剩余契约, 被剔除容器排序去重清单)——诚实上报 unenforced_containers。
    """
    dropped: set[str] = set()
    kept_contracts: list[dict] = []
    for contract in contracts:
        source = []
        for m in contract["source_modules"]:
            if _enforceable_container(repo, m):
                source.append(m)
            else:
                dropped.add(m)
        forbidden = []
        for m in contract["forbidden_modules"]:
            if _enforceable_container(repo, m):
                forbidden.append(m)
            else:
                dropped.add(m)
        if not source or not forbidden:
            continue
        kept_contracts.append({**contract, "source_modules": source, "forbidden_modules": forbidden})
    return kept_contracts, sorted(dropped)


def build_config(contracts: list[dict], root_packages: list[str]) -> str:
    lines = ["[importlinter]", "root_packages ="]
    lines += [f"    {pkg}" for pkg in root_packages]
    for i, contract in enumerate(contracts):
        lines += [
            "",
            f"[importlinter:contract:contract-{i}]",
            f"name = {contract['name']}",
            "type = forbidden",
            "source_modules =",
        ]
        lines += [f"    {m}" for m in contract["source_modules"]]
        lines.append("forbidden_modules =")
        lines += [f"    {m}" for m in contract["forbidden_modules"]]
    lines.append("")
    return "\n".join(lines)


def parse_broken(stdout: str) -> list[dict]:
    """Broken contracts 块 → 违例列表（按 (contract, importer, imported, line) 去重保首）。

    tsa dogfood 实证（work/probe_r4_tsa_raw.py，2026-11-05）：forbidden 契约
    同一条链列两遍——(容器,被禁模块) 聚合组在前、(模块,被禁模块) 明细组在后，
    且描述行 ~70 字符折行，折行片段无冒号尾（"X is not allowed to import"），
    不能当契约名；去重保首（首现于聚合组，契约名归属正确），描述片段按
    "is not allowed to import" 子串识别跳过。

    tsa 冒烟实证（2026-11-06，多链真实输出）：(1) 头行行号可多值 "(l.14, l.224)"
    ——正则允许多值取首个；(2) 链尾/链中边行（"a -> b (l.N)"）含 " -> "，绝不能
    落进契约名兜底分支污染 current_contract；(3) 同一条直接 import 边可同时违反
    两个契约——去重键必须含契约维度。
    """
    violations: list[dict] = []
    seen: set[tuple[str | None, str, str, int]] = set()
    current_contract: str | None = None
    in_block = False
    for line in stdout.splitlines():
        stripped = line.strip()
        if stripped == "Broken contracts":
            in_block = True
            continue
        if not in_block or not stripped:
            continue
        m = _VIOLATION.match(stripped)
        if m:
            key = (current_contract, m.group(1), m.group(2), int(m.group(3)))
            if key not in seen:
                seen.add(key)
                violations.append(
                    {
                        "contract": current_contract,
                        "importer": m.group(1),
                        "imported": m.group(2),
                        "line": int(m.group(3)),
                    }
                )
            continue
        if " -> " in stripped:
            continue  # 链中/链尾边行：不是违例头，也绝不能当契约名
        if stripped.endswith(":") or set(stripped) <= {"-"}:
            continue  # 描述行 / 破折线
        if "is not allowed to import" in stripped:
            continue  # 描述行（含折行片段），不覆盖契约名
        current_contract = stripped  # 契约名行
    return violations


def _execute(bin_path: str, repo: Path, config: Path, timeout: int):
    """lint-imports 子进程（可测缝）：返回 (rc, stdout) 或 None=超时。

    child env 钉 PYTHONUTF8=1：lint-imports 以 locale 编码（中文 Windows=GBK）
    读 UTF-8 的 importlinter.ini（契约名含中文）→ UnicodeDecodeError rc=1 无
    broken 块（R6' agent 长跑在 vrp 自仓实证）。

    child env 钉 COLUMNS=100000：click 在非 tty 下按 80 列折行输出（tsa 冒烟
    实证），长点分名把 "X is not allowed to import Y:" 折成两行 → parse_broken
    全部漏解析 → broken 契约 0 违例 0 入 P9。os.get_terminal_size 优先读
    COLUMNS，钉大值即不折行。

    R-AN: 树杀超时（procs.run_tree env 透传，#84）——MCP enforce 工具
    （mcp_server.py）直调 run→_execute：裸 run 超时只杀 console-script
    启动器直子，python 孙进程持管道孤儿 → None 只在孤儿自行退出后到达
    （MCP 工具预算外挂起，探针 15.1s vs 2s 预算实证）。
    """
    rr = procs.run_tree(
        [bin_path, f"--config={config}", "--no-cache", "--no-logo"],
        cwd=repo,
        timeout=timeout,
        env={**os.environ, "PYTHONUTF8": "1", "COLUMNS": "100000"},
    )
    if rr["timed_out"]:
        return None
    return rr["returncode"], rr["stdout"] or ""


def _anchor_for(con: sqlite3.Connection, file_path: str | None, line: int) -> str | None:
    """违例行所属符号 fid：覆盖行者优先，无则该文件首符号，再无则 None。"""
    if not file_path:
        return None
    row = con.execute(
        "SELECT fid FROM symbols WHERE file_path = ? AND start_line <= ? AND end_line >= ?"
        " ORDER BY start_line LIMIT 1",
        (file_path, line, line),
    ).fetchone()
    if row is None:
        row = con.execute(
            "SELECT fid FROM symbols WHERE file_path = ? ORDER BY start_line LIMIT 1",
            (file_path,),
        ).fetchone()
    return row[0] if row else None


def _write_findings(con: sqlite3.Connection, violations: list[dict], contracts: list[dict], structure_status: str, replace: bool = True) -> dict:
    if replace:  # C7 ② 分治混仓：单次清场由分治入口负责，此处只插不删
        con.execute("DELETE FROM findings WHERE source = ?", (FINDINGS_SOURCE,))
    by_name = {c["name"]: c for c in contracts}
    rows = []
    anchored = 0
    for v in violations:
        contract = by_name.get(v["contract"] or "", {})
        importer_file = None
        for candidate in _dotted_to_paths(v["importer"]):
            if con.execute(
                "SELECT 1 FROM symbols WHERE file_path = ? LIMIT 1", (candidate,)
            ).fetchone():
                importer_file = candidate
                break
        anchor = _anchor_for(con, importer_file, v["line"])
        if anchor:
            anchored += 1
        payload = json.dumps(
            {
                "contract": v["contract"],
                "source_layer": contract.get("source_layer"),
                "forbidden_layer": contract.get("forbidden_layer"),
                "importer": v["importer"],
                "imported": v["imported"],
                "line": v["line"],
                "structure_status": structure_status,
            },
            ensure_ascii=False,
        )
        rows.append(
            (
                PATHOLOGY,
                KIND,
                FINDINGS_SOURCE,
                anchor,
                None,
                importer_file,
                v["line"],
                v["line"],
                payload,
            )
        )
    con.executemany(
        "INSERT INTO findings (pathology, kind, source, anchor_fid, related_fid, file_path, start_line, end_line, payload_json)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        rows,
    )
    con.commit()
    return {"findings_written": len(rows), "anchored": anchored}


def _run_py(
    repo: Path,
    con: sqlite3.Connection,
    payload: dict,
    structure_status: str,
    derived: dict,
    timeout: int = DEFAULT_TIMEOUT,
    replace: bool = True,
) -> dict:
    """Python 引擎路径（import-linter）：自 run() 内联路径原样提取（C7 ①）。"""
    base = {"step": "s7-enforce"}
    containers = derived["containers"]
    built = build_contracts(payload, containers)
    contracts = built["contracts"]
    summary = {
        **base,
        "structure_status": structure_status,
        "contracts": len(contracts),
        "modules_with_containers": sum(1 for v in containers.values() if v),
        "unenforced_rules": built["unenforced_rules"],
        "unenforced_layers": built["unenforced_layers"],
    }
    if not contracts:
        return {
            **summary,
            "status": "not-enforceable",
            "reason": "no derivable contracts (single layer, fully-connected DAG, or layers without containers)",
        }
    # 容器可执法性过滤（真实冒烟实证）：根级 .py 模块/连字符目录/非包顶层会让
    # lint-imports config error——过滤后诚实上报，无剩余契约则 not-enforceable
    contracts, unenforced_containers = _filter_contracts(repo, contracts)
    summary["contracts"] = len(contracts)
    if unenforced_containers:
        summary["unenforced_containers"] = unenforced_containers
    if not contracts:
        return {
            **summary,
            "status": "not-enforceable",
            "reason": (
                "all containers unenforceable by import-linter "
                "(root-level .py modules, non-identifier dirs, or non-package tops)"
            ),
        }
    bin_path = find_import_linter()
    if not bin_path:
        return {
            **summary,
            "status": "enforcer-not-found",
            "reason": "lint-imports not found (pip install import-linter, or set VRP_IMPORT_LINTER_BIN)",
        }
    root_packages = sorted({m.split(".")[0] for c in contracts for m in c["source_modules"] + c["forbidden_modules"]})
    config = repo / CONF_TMPL.format(pid=os.getpid())
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(build_config(contracts, root_packages), encoding="utf-8", newline="\n")
    try:
        result = _execute(bin_path, repo, config, timeout)
    finally:
        config.unlink(missing_ok=True)
    if result is None:
        return {
            **summary,
            "status": "enforcer-failed",
            "reason": f"lint-imports timed out after {timeout}s",
        }
    rc, stdout = result
    if rc == 0:
        violations: list[dict] = []
    elif "Broken contracts" in stdout:
        violations = parse_broken(stdout)
    else:
        return {
            **summary,
            "status": "enforcer-failed",
            "reason": f"lint-imports rc={rc} without a broken-contracts block (config/environment error)",
            "stdout_tail": stdout[-500:],
        }
    stats = _STATS.search(stdout)
    kept = int(stats.group(1)) if stats else None
    broken = int(stats.group(2)) if stats else None
    written = _write_findings(con, violations, contracts, structure_status, replace=replace)
    return {
        **summary,
        "status": "ok",
        "enforcer": bin_path,
        "kept": kept,
        "broken": broken,
        "violations": len(violations),
        **written,
    }


def _cross_language_edges(
    con: sqlite3.Connection, payload: dict, langs: list[str]
) -> dict:
    """跨语言依赖边关联上报（C7 §4）：edges ⋈ symbols，只读，不写 findings。

    语言分类复用 assess._s7_engine_suffixes() 后缀集合（#89 单一事实源），
    只认本次分治 langs 内的引擎——.h 等多引擎竞争后缀按运行时归属解析
    （仅 c 在 langs → .h 归 c；仅 objc → 归 objc；c+objc 并存 → .h 双命中
    =歧义，跳过不猜）。模块归属：modules[].symbol_fids → fid→模块集合
    （一 fid 可属多模块，模块对全组合上报）。只上报两端均属 structure
    声明模块的边（未关联文件的跨语言边是索引面噪音，结构执法面不收）；
    跨语言边不参与层判定——不产生 P9 findings，只入 result。
    """
    from .assess import _s7_engine_suffixes

    suffixes = _s7_engine_suffixes()
    lang_exts = {lang: set(suffixes.get(lang, ())) for lang in langs}
    fid_to_mods: dict[str, set[str]] = {}
    for mod in payload.get("modules", []):
        if isinstance(mod, dict) and isinstance(mod.get("module_id"), str):
            for fid in mod.get("symbol_fids", []):
                if isinstance(fid, str):
                    fid_to_mods.setdefault(fid, set()).add(mod["module_id"])
    if not fid_to_mods:
        return {"groups": [], "total": 0}
    fid_lang: dict[str, str] = {}
    fids = list(fid_to_mods)
    for i in range(0, len(fids), 500):
        chunk = fids[i : i + 500]
        for fid, file_path in con.execute(
            "SELECT fid, file_path FROM symbols WHERE fid IN ({})".format(",".join("?" * len(chunk))),
            chunk,
        ):
            if not file_path:
                continue
            ext = Path(file_path.replace("\\", "/")).suffix.lower()
            matched = [lang for lang in langs if ext in lang_exts[lang]]
            if len(matched) == 1:
                fid_lang[fid] = matched[0]
    groups: dict[tuple[str, str, str, str], dict] = {}
    for src_fid, dst_fid, edge_type in con.execute(
        "SELECT src_fid, dst_fid, type FROM edges"
    ):
        src_lang = fid_lang.get(src_fid)
        dst_lang = fid_lang.get(dst_fid)
        if not src_lang or not dst_lang or src_lang == dst_lang:
            continue
        src_mods = sorted(fid_to_mods.get(src_fid, ()))
        dst_mods = sorted(fid_to_mods.get(dst_fid, ()))
        if not src_mods or not dst_mods:
            continue
        for sm in src_mods:
            for dm in dst_mods:
                key = (sm, dm, src_lang, dst_lang)
                group = groups.get(key)
                if group is None:
                    group = {
                        "src_module": sm,
                        "dst_module": dm,
                        "src_lang": src_lang,
                        "dst_lang": dst_lang,
                        "count": 0,
                        "types": {},
                        "sample_edge": {
                            "src_fid": src_fid,
                            "dst_fid": dst_fid,
                            "type": edge_type,
                        },
                    }
                    groups[key] = group
                group["count"] += 1
                group["types"][edge_type] = group["types"].get(edge_type, 0) + 1
    ordered = sorted(
        groups.values(),
        key=lambda g: (
            -g["count"],
            g["src_module"],
            g["dst_module"],
            g["src_lang"],
            g["dst_lang"],
        ),
    )
    return {"groups": ordered, "total": len(ordered)}


_CROSS_EDGE_CAP = 100

# #323 分治按语言清场：findings.file_path（importer 锚定路径）后缀 → 语言
# 归属（Path.suffix 精确查表，无前缀污染：.pm 不误归 objc 的 .m）。.h/.hpp
# 归 c——与仓级 .h 归属 c 优先一致（objc importer 锚定是 .m/.mm，.h 锚定
# 行只来自 c 引擎）。无主行（无 file_path/未知后缀）不属任何语言引擎，
# 分治入口统一清（滞留误导；分治混仓测试的 stale 锚即此形态——file_path
# NULL）。非本 run 语言的旧行（跨 run 语言集变化残留）不清不恢复：本次
# 未执法该语言≠其旧违例失效，保旧诚实。
_SUFFIX_TO_LANG: dict[str, str] = {
    ".py": "py",
    ".ts": "ts",
    ".tsx": "ts",
    ".js": "ts",
    ".jsx": "ts",
    ".mjs": "ts",
    ".cjs": "ts",
    ".go": "go",
    ".rs": "rs",
    ".java": "java",
    ".cs": "cs",
    ".kt": "kt",
    ".c": "c",
    ".cc": "c",
    ".cpp": "c",
    ".cxx": "c",
    ".h": "c",
    ".hpp": "c",
    ".hh": "c",
    ".hxx": "c",
    ".m": "objc",
    ".mm": "objc",
    ".php": "php",
    ".scala": "scala",
    ".rb": "ruby",
    ".dart": "dart",
    ".swift": "swift",
    ".zig": "zig",
    ".lua": "lua",
    ".pl": "perl",
    ".pm": "perl",
    ".erl": "erlang",
    ".hrl": "erlang",
    ".r": "r",
    ".clj": "clj",
    ".cljc": "clj",
    ".ml": "ocaml",
    ".mli": "ocaml",
}


def _lang_of_path(file_path: str | None) -> str | None:
    """findings.file_path → 语言归属（后缀查表；无/未知后缀 → None=无主）。"""
    if not file_path:
        return None
    return _SUFFIX_TO_LANG.get(Path(file_path).suffix.lower())


def _snapshot_s7_findings(con: sqlite3.Connection) -> list[tuple]:
    """分治前快照全部旧 s7 findings（按语言恢复用；量级=违例数，内存安全）。"""
    return con.execute(
        "SELECT pathology, kind, source, anchor_fid, related_fid, file_path,"
        " start_line, end_line, payload_json FROM findings WHERE source = ?",
        (FINDINGS_SOURCE,),
    ).fetchall()


def _clear_lang_findings(con: sqlite3.Connection, lang: str) -> int:
    """清该语言的旧 s7 findings（后缀归属，rowid 定位）。返回清除数。"""
    doomed = [
        rowid
        for rowid, file_path in con.execute(
            "SELECT rowid, file_path FROM findings WHERE source = ?",
            (FINDINGS_SOURCE,),
        )
        if _lang_of_path(file_path) == lang
    ]
    if doomed:
        con.execute(
            "DELETE FROM findings WHERE rowid IN ({})".format(",".join("?" * len(doomed))),
            doomed,
        )
    return len(doomed)


def _clear_orphan_s7_findings(con: sqlite3.Connection) -> int:
    """清无主旧 s7 findings（无 file_path/未知后缀——不属任何语言引擎）。"""
    doomed = [
        rowid
        for rowid, file_path in con.execute(
            "SELECT rowid, file_path FROM findings WHERE source = ?",
            (FINDINGS_SOURCE,),
        )
        if _lang_of_path(file_path) is None
    ]
    if doomed:
        con.execute(
            "DELETE FROM findings WHERE rowid IN ({})".format(",".join("?" * len(doomed))),
            doomed,
        )
    return len(doomed)


def _restore_lang_findings(con: sqlite3.Connection, snapshot: list[tuple], lang: str) -> int:
    """从快照恢复该语言旧 findings（语言段清场后 run 非 ok——失败保旧）。"""
    rows = [r for r in snapshot if _lang_of_path(r[5]) == lang]
    if rows:
        con.executemany(
            "INSERT INTO findings (pathology, kind, source, anchor_fid, related_fid,"
            " file_path, start_line, end_line, payload_json) VALUES (?,?,?,?,?,?,?,?,?)",
            rows,
        )
    return len(rows)


def _run_mixed(
    repo: Path,
    con: sqlite3.Connection,
    payload: dict,
    structure_status: str,
    langs: list[str],
    derived: dict,
    engines: list,
    timeout: int,
) -> dict:
    """混仓分治执法（C7 §3）：按语言清场 → 逐语言引擎（只插不删）→ 跨语言边 → 聚合。

    #323：旧「入口无条件清场」在失败语言上=旧违例静默丢失（探针坐实：
    纯 ts 同故障 enforcer-failed 保旧，混仓入口先清——同一故障仓形态
    决定旧违例存亡，违背「单语言行为不随仓形态漂移」）。改为：入口清
    无主行 + 快照全部旧行 → 预检失败不清（保旧）→ 每语言成功路径清该
    语言旧（后缀归属）→ run 后非 ok 从快照恢复该语言行（失败保旧与
    单语言对齐；restored_findings 计数透明）。每语言 run_X(replace=False)
    只插不删——多语言 findings 并存是本特性的核心交付（旧"混仓
    not-enforceable"缺口闭合）。timeout per-engine 全额不均摊（单语言
    行为不随仓形态漂移，分治 wall clock 最坏 N×timeout 诚实记档）。
    status 聚合：全 ok→ok；全同态→该态；否则 partial（新 status 值，
    消费面已核安全）。跨语言边 top 100 cap + 诚实总组数。
    """
    base = {"step": "s7-enforce"}
    snapshot = _snapshot_s7_findings(con)
    _clear_orphan_s7_findings(con)
    con.commit()
    by_name = {name: row for name, *row in engines}
    languages: dict[str, dict] = {}
    for lang in langs:  # langs 固定序：确定性执行序与呈现序
        if lang == "py":
            _clear_lang_findings(con, "py")
            con.commit()
            result = _run_py(
                repo, con, payload, structure_status, derived, timeout, replace=False
            )
            if result.get("status") != "ok":
                # 运行时失败：该语言旧已清，快照恢复保旧（与单语言失败拒写对齐）
                restored = _restore_lang_findings(con, snapshot, "py")
                if restored:
                    con.commit()
                    result["restored_findings"] = restored
            languages[lang] = result
            continue
        eng_derived, timeout_reason, orphan_key, run_fn = by_name[lang]
        if eng_derived.get("read_failed"):
            # 预检失败：不清不写——旧违例保旧（与单语言 enforcer-failed 拒写同语义）
            languages[lang] = {
                **base,
                "structure_status": structure_status,
                "status": "enforcer-failed",
                "reason": f"file read failed: {eng_derived['read_failed']}",
            }
            continue
        if timeout_reason and eng_derived.get("timed_out"):
            languages[lang] = {
                **base,
                "structure_status": structure_status,
                "status": "enforcer-failed",
                "reason": timeout_reason,
            }
            continue
        _clear_lang_findings(con, lang)
        con.commit()
        result = run_fn(
            repo,
            con,
            payload,
            structure_status,
            eng_derived["containers"],
            timeout,
            replace=False,
        )
        if result.get("status") != "ok":
            # 运行时失败（enforcer-failed/not-enforceable 等）：快照恢复保旧
            restored = _restore_lang_findings(con, snapshot, lang)
            if restored:
                con.commit()
                result["restored_findings"] = restored
        if orphan_key and eng_derived.get("orphan_files"):
            result[orphan_key] = eng_derived["orphan_files"]
        languages[lang] = result
    cross = _cross_language_edges(con, payload, langs)
    statuses = {result["status"] for result in languages.values()}
    if statuses == {"ok"}:
        status = "ok"
    elif len(statuses) == 1:
        status = statuses.pop()
    else:
        status = "partial"
    out: dict = {
        **base,
        "structure_status": structure_status,
        "status": status,
        "languages": languages,
        "cross_language_edges": cross["groups"][:_CROSS_EDGE_CAP],
        "cross_language_edge_groups_total": cross["total"],
        "timeout_note": (
            f"per-engine timeout {timeout}s each;"
            f" mixed wall clock worst case {len(langs) * timeout}s"
        ),
    }
    if all(isinstance(r.get("violations"), int) for r in languages.values()):
        out["violations"] = sum(r["violations"] for r in languages.values())
    if all(isinstance(r.get("findings_written"), int) for r in languages.values()):
        out["findings_written"] = sum(
            r["findings_written"] for r in languages.values()
        )
        out["anchored"] = sum(r["anchored"] for r in languages.values())
    return out


def run(repo: Path, con: sqlite3.Connection, timeout: int = DEFAULT_TIMEOUT) -> dict:
    """执法入口：structure(active) → 契约生成 → lint-imports → P9 findings（幂等）。

    单语言走该语言引擎（字节级不变）；混语言（langs>1）分治（C7）：
    单次清场 → 逐语言引擎只插不删 → 跨语言边上报 → status 聚合。
    """
    repo = Path(repo)
    base = {"step": "s7-enforce"}
    info = curate_mod.get_structure(con)
    if info is None or info["payload"] is None:
        return {
            **base,
            "status": "skipped",
            "reason": "no ingested structure (run 'vrp curate' first)",
        }
    payload = info["payload"]
    structure_status = info["status"]
    if structure_status != "active":
        return {
            **base,
            "status": "skipped",
            "reason": f"structure status={structure_status} (only active is enforceable)",
        }
    derived = derive_containers(con, payload)
    containers = derived["containers"]
    from .s7_enforce_c import (  # 惰性导入防环（c 模块 import 本模块常量）
        derive_c_containers,
        run_c,
    )
    from .s7_enforce_clj import (  # 惰性导入防环（clj 模块 import 本模块常量）
        derive_clj_containers,
        run_clj,
    )
    from .s7_enforce_cs import (  # 惰性导入防环（cs 模块 import 本模块常量）
        derive_cs_containers,
        run_cs,
    )
    from .s7_enforce_dart import (  # 惰性导入防环（dart 模块 import 本模块常量）
        derive_dart_containers,
        run_dart,
    )
    from .s7_enforce_erlang import (  # 惰性导入防环（erlang 模块 import 本模块常量）
        derive_erlang_containers,
        run_erlang,
    )
    from .s7_enforce_go import (  # 惰性导入防环（go 模块 import 本模块常量）
        derive_go_containers,
        run_go,
    )
    from .s7_enforce_java import (  # 惰性导入防环（java 模块 import 本模块常量）
        derive_java_containers,
        run_java,
    )
    from .s7_enforce_kt import (  # 惰性导入防环（kt 模块 import 本模块常量）
        derive_kt_containers,
        run_kt,
    )
    from .s7_enforce_lua import (  # 惰性导入防环（lua 模块 import 本模块常量）
        derive_lua_containers,
        run_lua,
    )
    from .s7_enforce_objc import (  # 惰性导入防环（objc 模块 import 本模块常量）
        derive_objc_containers,
        run_objc,
    )
    from .s7_enforce_ocaml import (  # 惰性导入防环（ocaml 模块 import 本模块常量）
        derive_ocaml_containers,
        run_ocaml,
    )
    from .s7_enforce_perl import (  # 惰性导入防环（perl 模块 import 本模块常量）
        derive_perl_containers,
        run_perl,
    )
    from .s7_enforce_php import (  # 惰性导入防环（php 模块 import 本模块常量）
        derive_php_containers,
        run_php,
    )
    from .s7_enforce_r import (  # 惰性导入防环（r 模块 import 本模块常量）
        derive_r_containers,
        run_r,
    )
    from .s7_enforce_rs import (  # 惰性导入防环（rs 模块 import 本模块常量）
        derive_rs_containers,
        run_rs,
    )
    from .s7_enforce_ruby import (  # 惰性导入防环（ruby 模块 import 本模块常量）
        derive_ruby_containers,
        run_ruby,
    )
    from .s7_enforce_scala import (  # 惰性导入防环（scala 模块 import 本模块常量）
        derive_scala_containers,
        run_scala,
    )
    from .s7_enforce_swift import (  # 惰性导入防环（swift 模块 import 本模块常量）
        derive_swift_containers,
        run_swift,
    )
    from .s7_enforce_ts import (  # 惰性导入防环（ts 模块顶层反向 import 本模块）
        derive_ts_containers,
        run_ts,
    )
    from .s7_enforce_zig import (  # 惰性导入防环（zig 模块 import 本模块常量）
        derive_zig_containers,
        run_zig,
    )

    ts_derived = derive_ts_containers(con, payload)
    go_derived = derive_go_containers(con, payload)
    rs_derived = derive_rs_containers(repo, con, payload, timeout)
    java_derived = derive_java_containers(repo, con, payload, timeout)
    cs_derived = derive_cs_containers(repo, con, payload, timeout)
    kt_derived = derive_kt_containers(repo, con, payload, timeout)
    c_derived = derive_c_containers(con, payload)
    php_derived = derive_php_containers(repo, con, payload, timeout)
    scala_derived = derive_scala_containers(repo, con, payload, timeout)
    ruby_derived = derive_ruby_containers(repo, con, payload, timeout)
    dart_derived = derive_dart_containers(repo, con, payload, timeout)
    swift_derived = derive_swift_containers(repo, con, payload)
    zig_derived = derive_zig_containers(repo, con, payload)
    lua_derived = derive_lua_containers(repo, con, payload)
    objc_derived = derive_objc_containers(con, payload)
    perl_derived = derive_perl_containers(repo, con, payload, timeout)
    erlang_derived = derive_erlang_containers(repo, con, payload, timeout)
    r_derived = derive_r_containers(repo, con, payload, timeout)
    clj_derived = derive_clj_containers(repo, con, payload, timeout)
    ocaml_derived = derive_ocaml_containers(con, payload)
    has = {
        "py": any(containers.values()),
        "ts": any(ts_derived["containers"].values()),
        "go": any(go_derived["containers"].values()),
        "rs": rs_derived["rs_files"] > 0,
        "java": java_derived["java_files"] > 0,
        "cs": cs_derived["cs_files"] > 0,
        "kt": kt_derived["kt_files"] > 0,
        "objc": objc_derived["objc_files"] > 0,
        "php": php_derived["php_files"] > 0,
        "scala": scala_derived["scala_files"] > 0,
        "ruby": ruby_derived["ruby_files"] > 0,
        "dart": dart_derived["dart_files"] > 0,
        "swift": swift_derived["swift_files"] > 0,
        "zig": zig_derived["zig_files"] > 0,
        "lua": lua_derived["lua_files"] > 0,
        "perl": perl_derived["perl_files"] > 0,
        "erlang": erlang_derived["erlang_files"] > 0,
        "r": r_derived["r_files"] > 0,
        "clj": clj_derived["clj_files"] > 0,
        "ocaml": ocaml_derived["ocaml_files"] > 0,
    }
    # .h 归属：.m/.mm 在仓（has["objc"]）且无 C 源文件时 .h 归 objc 引擎——
    # 纯 ObjC 仓（.h+.m）不算 c 混仓；.c 与 .m 并存则诚实 c+objc 混仓
    has["c"] = c_derived["c_files"] > 0 and (
        c_derived.get("c_source_files", 0) > 0 or not has["objc"]
    )
    langs = [
        name
        for name in (
            "py", "ts", "go", "rs", "java", "cs", "kt", "c", "objc",
            "php", "scala", "ruby", "dart", "swift", "zig", "lua",
            "perl", "erlang", "r", "clj", "ocaml",
        )
        if has[name]
    ]
    # 引擎分派表（C7 ①表驱动）：行 = (name, derived, timeout_reason,
    # orphan_key, run_fn)，行序 = 旧 if 链 dispatch 序（单语言下至多一行
    # 命中，顺序仅为转写保真；分治混仓按 langs 固定序遍历——单语言与
    # 分治共用同一张表，唯一执行定义点，两处复写漂移面消除）。timeout_reason=None 表示无 dispatch 层
    # 超时预检（go 超时在 run_go 内部树杀 go list 自处理；c/objc/ocaml/
    # swift/zig/lua/ts/py 扫描无超时面）。orphan_key=None 表示无 orphan
    # 合并面（r/clj/dart 的 orphan 只影响引擎内部跳过不透出；swift 的
    # orphan_swift_files 由 run_swift 自带进 result；go 的 orphan 在图
    # 构建内部消化）。
    engines = [
        ("go", go_derived, None, None, run_go),
        ("rs", rs_derived, f"rust mod tree build exceeded {timeout}s (partial results discarded)", "orphan_rs_files", run_rs),
        ("java", java_derived, f"java scan exceeded {timeout}s (partial results discarded)", "orphan_java_files", run_java),
        ("cs", cs_derived, f"c# scan exceeded {timeout}s (partial results discarded)", "orphan_cs_files", run_cs),
        ("kt", kt_derived, f"kotlin scan exceeded {timeout}s (partial results discarded)", "orphan_kt_files", run_kt),
        ("c", c_derived, None, None, run_c),
        ("objc", objc_derived, None, None, run_objc),
        ("perl", perl_derived, f"perl scan exceeded {timeout}s (partial results discarded)", "orphan_perl_files", run_perl),
        ("erlang", erlang_derived, f"erlang scan exceeded {timeout}s (partial results discarded)", "orphan_erlang_files", run_erlang),
        ("r", r_derived, f"r scan exceeded {timeout}s (partial results discarded)", None, run_r),
        ("clj", clj_derived, f"clojure scan exceeded {timeout}s (partial results discarded)", None, run_clj),
        ("ocaml", ocaml_derived, None, None, run_ocaml),
        ("php", php_derived, f"php scan exceeded {timeout}s (partial results discarded)", "orphan_php_files", run_php),
        ("scala", scala_derived, f"scala scan exceeded {timeout}s (partial results discarded)", "orphan_scala_files", run_scala),
        ("ruby", ruby_derived, f"ruby scan exceeded {timeout}s (partial results discarded)", "orphan_ruby_files", run_ruby),
        ("dart", dart_derived, f"dart scan exceeded {timeout}s (partial results discarded)", None, run_dart),
        ("swift", swift_derived, None, None, run_swift),
        ("zig", zig_derived, None, None, run_zig),
        ("lua", lua_derived, None, None, run_lua),
        ("ts", ts_derived, None, None, run_ts),
    ]
    if len(langs) > 1:
        return _run_mixed(
            repo, con, payload, structure_status, langs, derived, engines, timeout
        )
    for name, eng_derived, timeout_reason, orphan_key, run_fn in engines:
        if not has[name]:
            continue
        if eng_derived.get("read_failed"):
            return {
                **base,
                "structure_status": structure_status,
                "status": "enforcer-failed",
                "reason": f"file read failed: {eng_derived['read_failed']}",
            }
        if timeout_reason and eng_derived.get("timed_out"):
            return {
                **base,
                "structure_status": structure_status,
                "status": "enforcer-failed",
                "reason": timeout_reason,
            }
        result = run_fn(repo, con, payload, structure_status, eng_derived["containers"], timeout)
        if orphan_key and eng_derived.get("orphan_files"):
            result[orphan_key] = eng_derived["orphan_files"]
        return result
    if not has["py"]:
        all_derived = (
            derived, ts_derived, go_derived, rs_derived, java_derived, cs_derived,
            kt_derived, c_derived, php_derived, scala_derived, ruby_derived,
            dart_derived, swift_derived, zig_derived, lua_derived, objc_derived,
            perl_derived, erlang_derived, r_derived, clj_derived, ocaml_derived,
        )
        if any(d["extensions"] for d in all_derived):
            seen = ", ".join(
                sorted(set().union(*(set(d["extensions"]) for d in all_derived)))
            )
            return {
                **base,
                "status": "language-unsupported",
                "reason": (
                    f"no enforceable containers (seen: {seen}); supported: .py (import-linter),"
                    " .ts/.tsx/.js/.jsx/.mjs/.cjs (dependency-cruiser), .go (go list),"
                    " .rs (built-in use parser), .java (built-in package/import parser),"
                    " .cs (built-in namespace/using parser), .kt (built-in package/import parser),"
                    " .c/.cc/.cpp/.h etc. (built-in include parser),"
                    " .php (built-in namespace/use parser),"
                    " .scala (built-in package/import parser),"
                    " .rb (built-in module/require parser),"
                    " .dart (built-in import parser),"
                    " .swift (built-in Package.swift target parser),"
                    " .zig (built-in @import parser),"
                    " .lua (built-in require parser),"
                    " .m/.mm (built-in #import parser),"
                    " .pl/.pm (built-in package/use parser),"
                    " .erl (built-in module/call parser),"
                    " .r/.R (built-in source/package parser),"
                    " .clj/.cljc (built-in namespace/require parser),"
                    " .ml/.mli (built-in module/open parser)"
                ),
                "structure_status": structure_status,
            }
        return {
            **base,
            "status": "not-enforceable",
            "reason": "no containers resolved from symbol_fids",
            "structure_status": structure_status,
        }
    return _run_py(repo, con, payload, structure_status, derived, timeout)

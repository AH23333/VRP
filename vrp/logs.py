"""#267 B6-1 件 A：运行时日志证据 vrp logs（GMH 双向集成，设计稿-B6 已批）。

中立日志 JSON 摄取（与 traces 同哲学——生产者外部，模板化外部化 D1b：
输入自带 template（Drain 思想产物），VRP 零 Drain 树零第三方依赖）：

- 输入：{"events": [{"ts": int_ms, "kind": str, "module": str,
  "level": "info"|"warn"|"error", "template": str, "attrs": {...}}],
  "label": "..."}——module=仓相对文件路径或模块名（可空）；attrs 仅供
  采集侧上下文，存储面聚合不存（行键=module/kind/level/template）。
- 存 runtime_logs 表（label/module/kind/level/template 键 → count/
  first_ts/last_ts）；per label 整批替换（同 label 重导入 = DELETE 后
  INSERT，幂等——traces 同型）；跨 etl 经 OWNED_TABLES 快照回灌存续。
- 对账四象限（互证第一桩）：module×level 聚合（error+warn=动态痛）
  ×静态 findings 面加权（file 精确或目录前缀 join）——both（双高=
  优先处置）/ dynamic_only（动高静低=xcheck ca_only 同型信号）/
  static_quiet（静高动低=候选未发生）/ quiet（双低）。

红线：观测证据独立表，不并入静态 facts（静态分析本体红线）；互证面
只读对账，不回写 findings/评分；形状违例整文件拒绝（诚实失败优于
部分采信——curate 原子性同哲学）；写入经 CLI `_open_facts_rw`
（M4 新鲜度硬闸同族）。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

DEFAULT_LABEL = "unlabeled"
LEVELS = ("info", "warn", "error")
QUADRANT_SAMPLE_CAP = 20
MODULE_DETAIL_CAP = 50


def _load_logs_file(file_path: Path) -> dict:
    """读中立日志 JSON；形状守卫（events 数组 + 可选 label）。"""
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"logs: {file_path} is not valid JSON: {exc}")
    if not isinstance(raw, dict):
        raise SystemExit(f"logs: {file_path} must be a JSON object with an 'events' array")
    events = raw.get("events")
    if not isinstance(events, list):
        raise SystemExit(f"logs: {file_path} 'events' must be an array")
    label = raw.get("label")
    if label is not None and not isinstance(label, str):
        raise SystemExit(f"logs: {file_path} 'label' must be a string")
    return {"events": events, "label": label}


def _norm_ts(i: int, event: dict):
    """ts 归一：int（ms）或 None；bool 非 int（Python 子类陷阱显式排雷）。"""
    ts = event.get("ts")
    if ts is None:
        return None
    if isinstance(ts, bool) or not isinstance(ts, int):
        raise SystemExit(f"logs: events[{i}] 'ts' must be an integer (epoch ms) or null")
    return ts


def _group_events(events: list) -> dict[tuple[str, str, str, str], tuple[int, int | None, int | None]]:
    """events → (module, kind, level, template) 聚合组：count/first_ts/last_ts。

    形状违例整文件拒绝；attrs 仅形状校验不存储（行键聚合口径）。
    """
    groups: dict[tuple[str, str, str, str], tuple[int, int | None, int | None]] = {}
    for i, event in enumerate(events):
        if not isinstance(event, dict):
            raise SystemExit(f"logs: events[{i}] must be an object")
        level = event.get("level")
        if level not in LEVELS:
            raise SystemExit(
                f"logs: events[{i}] 'level' must be one of: {', '.join(LEVELS)}"
            )
        template = event.get("template")
        if not isinstance(template, str) or not template:
            raise SystemExit(f"logs: events[{i}] 'template' must be a non-empty string")
        module = event.get("module", "")
        if not isinstance(module, str):
            raise SystemExit(f"logs: events[{i}] 'module' must be a string")
        kind = event.get("kind", "")
        if not isinstance(kind, str):
            raise SystemExit(f"logs: events[{i}] 'kind' must be a string")
        attrs = event.get("attrs", {})
        if not isinstance(attrs, dict):
            raise SystemExit(f"logs: events[{i}] 'attrs' must be an object")
        ts = _norm_ts(i, event)
        key = (module, kind, level, template)
        count, first_ts, last_ts = groups.get(key, (0, None, None))
        first_ts = ts if first_ts is None else (ts if ts is not None and ts < first_ts else first_ts)
        last_ts = ts if last_ts is None else (ts if ts is not None and ts > last_ts else last_ts)
        groups[key] = (count + 1, first_ts, last_ts)
    return groups


def _agg_from_rows(rows) -> dict[str, dict[str, int]]:
    """(module, level, count) 行流 → per-module level 计数（跨 label/模板累加）。"""
    agg: dict[str, dict[str, int]] = {}
    for module, level, count in rows:
        row = agg.setdefault(module, {"info": 0, "warn": 0, "error": 0, "events": 0})
        if level in LEVELS:
            row[level] += count
        row["events"] += count
    return agg


def _module_agg(con: sqlite3.Connection) -> dict[str, dict[str, int]]:
    """runtime_logs 全表 → per-module level 计数（SQL GROUP BY，跨 label 累加）。"""
    return _agg_from_rows(
        con.execute(
            "SELECT module, level, SUM(count) FROM runtime_logs GROUP BY module, level"
        )
    )


def _static_by_file(con: sqlite3.Connection) -> dict[str, int]:
    """findings 面：per file_path 计数（静态病理浓度）。"""
    return {
        file_path: count
        for file_path, count in con.execute(
            "SELECT file_path, COUNT(*) FROM findings"
            " WHERE file_path IS NOT NULL GROUP BY file_path"
        )
    }


def _matched_static_count(module: str, static_by_file: dict[str, int]) -> int:
    """module ↔ 静态 findings join：file 精确或目录前缀（边界安全）。"""
    if module in static_by_file:
        return static_by_file[module]
    prefix = module.rstrip("/") + "/"
    return sum(count for path, count in static_by_file.items() if path.startswith(prefix))


def _covers(module: str, file_path: str) -> bool:
    """反向覆盖：module 是否声索该 file（精确或目录前缀）。"""
    return file_path == module or file_path.startswith(module.rstrip("/") + "/")


def _quadrant_face(
    module_agg: dict[str, dict[str, int]],
    static_by_file: dict[str, int],
) -> dict:
    """对账四象限（纯函数，可测真值表）。

    动态痛=error+warn>0；静态信号=join 到的 findings>0；
    both=双高（优先处置）/ dynamic_only=动高静低（xcheck ca_only 同型）/
    static_only=模块静高动低（有案无痛）/ quiet=双低；
    static_quiet=静态有案文件无任何动态痛声索（候选未发生）。
    """
    both: list[str] = []
    dynamic_only: list[str] = []
    static_only: list[str] = []
    quiet: list[str] = []
    details: list[dict] = []
    for module in sorted(module_agg):
        row = module_agg[module]
        pain = row["error"] + row["warn"] > 0
        static_ct = _matched_static_count(module, static_by_file)
        if pain and static_ct > 0:
            both.append(module)
            quadrant = "both"
        elif pain:
            dynamic_only.append(module)
            quadrant = "dynamic_only"
        elif static_ct > 0:
            static_only.append(module)
            quadrant = "static_only"
        else:
            quiet.append(module)
            quadrant = "quiet"
        details.append(
            {
                "module": module,
                "info": row["info"],
                "warn": row["warn"],
                "error": row["error"],
                "events": row["events"],
                "static_findings": static_ct,
                "quadrant": quadrant,
            }
        )
    pain_modules = [m for m in module_agg if module_agg[m]["error"] + module_agg[m]["warn"] > 0]
    static_quiet = [
        path
        for path in sorted(static_by_file)
        if not any(_covers(m, path) for m in pain_modules)
    ]
    details.sort(key=lambda d: (-d["events"], d["module"]))
    return {
        "quadrants": {
            "both": {"count": len(both), "modules": both[:QUADRANT_SAMPLE_CAP]},
            "dynamic_only": {"count": len(dynamic_only), "modules": dynamic_only[:QUADRANT_SAMPLE_CAP]},
            "static_only": {"count": len(static_only), "modules": static_only[:QUADRANT_SAMPLE_CAP]},
            "static_quiet": {"count": len(static_quiet), "files": static_quiet[:QUADRANT_SAMPLE_CAP]},
            "quiet": {"count": len(quiet)},
        },
        "modules_logged": len(module_agg),
        "events_total": sum(row["events"] for row in module_agg.values()),
        "static_findings_total": sum(static_by_file.values()),
        "static_files_total": len(static_by_file),
        "module_details": details[:MODULE_DETAIL_CAP],
    }


def ingest_logs(con: sqlite3.Connection, file_path: Path, label: str | None = None) -> dict:
    """导入中立日志文件 → runtime_logs（per label 整批替换）+ 对账四象限收据。

    label 优先级：CLI 参数 > 文件 'label' 字段 > "unlabeled"（traces 同默认）。
    """
    file_path = Path(file_path)
    if not file_path.is_file():
        raise SystemExit(f"logs: file not found: {file_path}")
    payload = _load_logs_file(file_path)
    run_label = label or payload["label"] or DEFAULT_LABEL
    groups = _group_events(payload["events"])
    con.execute("DELETE FROM runtime_logs WHERE label = ?", (run_label,))
    con.executemany(
        "INSERT INTO runtime_logs (label, module, kind, level, template, count, first_ts, last_ts)"
        " VALUES (?,?,?,?,?,?,?,?)",
        [
            (run_label, module, kind, level, template, count, first_ts, last_ts)
            for (module, kind, level, template), (count, first_ts, last_ts) in sorted(groups.items())
        ],
    )
    con.commit()
    module_rows = [
        (module, level, count)
        for (module, _kind, level, _template), (count, _first_ts, _last_ts) in groups.items()
    ]
    face = _quadrant_face(_agg_from_rows(module_rows), _static_by_file(con))
    return {
        "ok": True,
        "label": run_label,
        "file": str(file_path),
        "events": len(payload["events"]),
        "stored_groups": len(groups),
        "modules": len({module for (module, _k, _l, _t) in groups}),
        **face,
        "note": "runtime log evidence ingested (neutral format, per-label whole-run"
        " replace, template pre-tokenized by producer); quadrants weigh"
        " module x level (error+warn = dynamic pain) against static findings"
        " per file (exact or directory-prefix join): both = fix first;"
        " dynamic_only = static-blind runtime pain (xcheck ca_only-type"
        " signal); static_quiet = statically-flagged files with no runtime"
        " pain observed (candidates never fired)",
    }


def runtime_logs_report(con: sqlite3.Connection) -> dict:
    """读面：全 runtime_logs（跨 label）四象限对账报告（MCP/chat 消费面）。"""
    present = con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'runtime_logs'"
    ).fetchone()
    if present is None:
        return {
            "ok": True,
            "labels": [],
            "quadrants": {
                "both": {"count": 0, "modules": []},
                "dynamic_only": {"count": 0, "modules": []},
                "static_only": {"count": 0, "modules": []},
                "static_quiet": {"count": 0, "files": []},
                "quiet": {"count": 0},
            },
            "modules_logged": 0,
            "events_total": 0,
            "static_findings_total": 0,
            "static_files_total": 0,
            "module_details": [],
            "note": "runtime_logs table not present - run 'vrp logs <repo> --file logs.json' first",
        }
    labels = [
        row[0]
        for row in con.execute("SELECT DISTINCT label FROM runtime_logs ORDER BY label")
    ]
    face = _quadrant_face(_module_agg(con), _static_by_file(con))
    return {
        "ok": True,
        "labels": labels,
        **face,
        "note": "runtime log evidence face (all labels): quadrants weigh module x"
        " level (error+warn = dynamic pain) against static findings per file"
        " (exact or directory-prefix join); both = fix first; dynamic_only ="
        " static-blind runtime pain; static_quiet = statically-flagged files"
        " with no runtime pain observed",
    }

"""#269 B6-4' 件 1：通用 pytest 调用对采集器（D6 dogfood 裁决，设计稿-B6 已批）。

VRP 自 dogfood 首桩：采集器在 VRP 仓（被分析仓=VRP 自己，不违 D2——D2 禁的
是 GMH 格式知识进 VRP，本模块零仓特判，对任意仓通用）；入口 `python -m
vrp.pytest_trace_collect`（不加 CLI 子命令——D5 的 78 终面不动）。

- 机理：sys.setprofile 挂钩（仅 'call' 事件），进程内跑 pytest.main——
  每次仓内 .py 调用记 (caller_qn, callee_qn) 计数对。
- 过滤面（GMH 件 B 同型）：仓外帧排除（co_filename 不在 root 下）；
  非 .py 排除；'<' qualname（<locals> 族）排除——符号面无此形态；
  自身模块帧排除（采集器不观测自己）；自环跳过（静态边零自环口径一致）。
- qn 对齐规则（与 symbols.qualified_name 实测对齐，方法/嵌套经 co_qualname
  点接）：{project}.{仓相对 .py 路径去扩展名 /→.}.{co_qualname}；
  project 默认=仓根目录名（--project 可覆写）。
- 输出：中立 traces JSON（`vrp traces --file` 直接摄取）——
  {"traces": [{"caller", "callee", "count"}], "label"}；
  label 默认 pytest-<UTC 日期>。

红线：纯 stdlib；pytest 延迟导入（vrp 零第三方运行时依赖面不动）；
per-filename 前缀缓存为实例态（零模块级可变状态——test_module_scope 纪律）。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

DEFAULT_LABEL_PREFIX = "pytest-"


class TraceCollector:
    """sys.setprofile 'call' 事件采集器：仓内 .py 调用对 → qn 对计数。"""

    def __init__(self, root: Path, project: str | None = None) -> None:
        self.root = Path(root).resolve()
        self.project = project or self.root.name
        self._own_file = str(Path(__file__).resolve())
        # co_filename → qn 前缀（"" 表 None——缓存哨兵，实例态）
        self._prefix_cache: dict[str, str] = {}
        self.pairs: dict[tuple[str, str], int] = {}

    def _qn_prefix(self, filename: str) -> str | None:
        """co_filename → qn 前缀（"project.module.dots."）；仓外/非 .py/自身帧 → None。

        per-filename 前缀缓存（GMH 件 B 同型；"" 哨兵区分"未查"与"查得 None"）。
        """
        cached = self._prefix_cache.get(filename)
        if cached:
            return cached
        if filename in self._prefix_cache:
            return None
        prefix = ""
        if filename != self._own_file:
            path = Path(filename)
            try:
                rel = path.relative_to(self.root)
            except ValueError:
                rel = None
            if rel is not None and rel.suffix == ".py":
                # __init__.py → 模块名去 __init__ 段（Python import 语义；与静态 ETL
                # symbols.qualified_name 对齐——#270 dogfood 实证：MarketTwin
                # packages/sentiment/__init__.py 内函数 17 对 unresolved 根因）
                parts = rel.with_suffix("").parts
                if parts and parts[-1] == "__init__":
                    parts = parts[:-1]
                mod = ".".join(parts)
                prefix = f"{self.project}.{mod}." if mod else f"{self.project}."
        self._prefix_cache[filename] = prefix
        return prefix or None

    def _qn(self, filename: str, qualname: str) -> str | None:
        if "<" in qualname:
            return None  # <locals> 族不具符号面
        prefix = self._qn_prefix(filename)
        if prefix is None:
            return None
        return f"{prefix}{qualname}"

    def _profile(self, frame, event, arg) -> None:
        if event != "call":
            return
        code = frame.f_code
        callee = self._qn(code.co_filename, code.co_qualname)
        if callee is None:
            return
        back = frame.f_back
        if back is None:
            return
        caller = self._qn(back.f_code.co_filename, back.f_code.co_qualname)
        if caller is None or caller == callee:
            return
        key = (caller, callee)
        self.pairs[key] = self.pairs.get(key, 0) + 1

    def run_pytest(self, pytest_args: list[str]) -> int:
        """sys.setprofile 挂钩下进程内跑 pytest.main；退出码透传（finally 恒卸钩）。"""
        import pytest  # 延迟导入：vrp 零第三方运行时依赖面不动

        sys.setprofile(self._profile)
        try:
            rc = pytest.main(list(pytest_args))
        finally:
            sys.setprofile(None)
        return int(rc)

    def to_payload(self, label: str) -> dict:
        """pairs → 中立 traces JSON payload（`vrp traces --file` 直摄）。"""
        return {
            "traces": [
                {"caller": caller, "callee": callee, "count": count}
                for (caller, callee), count in sorted(self.pairs.items())
            ],
            "label": label,
        }


def default_label() -> str:
    """默认 label：pytest-<UTC 日期>（跨时区确定性——机器面纪律）。"""
    return f"{DEFAULT_LABEL_PREFIX}{time.strftime('%Y%m%d', time.gmtime())}"


def collect(
    root: Path,
    pytest_args: list[str],
    label: str | None = None,
    project: str | None = None,
) -> tuple[dict, int]:
    """采集主入口：返回 (中立 traces payload, pytest rc)。"""
    collector = TraceCollector(root, project=project)
    rc = collector.run_pytest(pytest_args)
    return collector.to_payload(label or default_label()), rc


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m vrp.pytest_trace_collect",
        description="B6-4' dogfood piece 1: generic pytest call-pair collector"
        " (sys.setprofile 'call' events; repo-internal .py both ends;"
        " '<' qualnames, own-module frames and self-pairs excluded;"
        " qn rule {project}.{repo-relative py path dots}.{co_qualname});"
        " emits neutral traces JSON for 'vrp traces --file'",
    )
    parser.add_argument(
        "pytest_args",
        nargs=argparse.REMAINDER,
        help="pytest args (parser options must come first; e.g. --out t.json tests/ -q)",
    )
    parser.add_argument("--root", default=".", help="repo root (default: current directory)")
    parser.add_argument("--out", required=True, help="output traces JSON file")
    parser.add_argument("--label", help=f"run label (default: {DEFAULT_LABEL_PREFIX}<UTC date>)")
    parser.add_argument("--project", help="qn project prefix (default: root directory name)")
    args = parser.parse_args(argv)
    pytest_args = [a for a in args.pytest_args if a != "--"]
    if not pytest_args:
        parser.error("pytest args required (e.g. --out t.json tests/ -q)")
    payload, rc = collect(
        Path(args.root),
        pytest_args,
        label=args.label,
        project=args.project,
    )
    out = Path(args.out)
    if out.parent != Path(""):
        out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        f"collected {len(payload['traces'])} pairs -> {out}"
        f" (label: {payload['label']}; pytest rc: {rc})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())

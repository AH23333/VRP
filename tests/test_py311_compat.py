"""#368：PEP 701 兼容门——requires-python >= 3.11 的语法面静态验证。

根因实录：vrp/render.py:1397（replacement field 内换行）+
vrp/review.py:99（f-string 内嵌同引号 f-string）两处 3.12-only
语法（PEP 701）——本机 3.13 掩盖（解释器合法运行），3.11/3.12
消费者 import 即 SyntaxError（requires-python=">=3.11" 承诺破）；
ruff 0.17.3 invalid-syntax 抓出（target-version 推断 3.11）。
本门=ast.parse feature_version=(3,11) 全仓扫描——未来 3.12+
语法进仓 quick 直接红，不再依赖解释器版本侥幸。
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _py311_targets() -> list[Path]:
    """承诺面圈定：产品+测试+安装脚本+文档包标记——work/ 沙箱与
    .vrp/ 本地产物不在承诺面（requires-python 面外的工具沙箱）。"""
    targets: list[Path] = []
    for pattern in ("*.py", "vrp/**/*.py", "tests/**/*.py", "docs/**/*.py"):
        targets.extend(ROOT.glob(pattern))
    return sorted(p for p in targets if p.is_file())


def test_all_promise_files_parse_as_py311():
    files = _py311_targets()
    assert len(files) > 150  # 圈定面健康度（扫描面失效即红）
    bad: list[str] = []
    for py in files:
        try:
            ast.parse(
                py.read_text(encoding="utf-8"),
                filename=str(py),
                feature_version=(3, 11),
            )
        except SyntaxError as exc:
            bad.append(f"{py.relative_to(ROOT)}:{exc.lineno}: {exc.msg}")
    assert not bad, "3.12+ syntax broke the >=3.11 promise:\n" + "\n".join(bad)

"""GG3 渲染层回归验收（#344）：标准报告页确定性截图+基线 sha256 对比。

#337-#340 渲染层四连批的人肉目检流程（Edge headless 截图+人工/多模态
复核，三轮重复实录=触发证据）工具化；产物形态对齐 archify v3.3.4
visual-check（PNG×视口+JSON 清单）的 vrp 壳层语义。

边界与红线：
- 浏览器=系统 Edge（系统组件非 pip 依赖，doctor 不注册——非 bootstrap
  沙箱引擎，bandit 三级降级同型先例）；VRP_EDGE_BIN 可覆写（任意
  Chromium 系可执行）；全部缺失→status=skipped 诚实零截图，不静默。
- 产物全静态（PNG+visualcheck.json）；manifest 确定性——sha256 键、
  页序、视口序稳定，零时间戳（M17/Y25 同纪律）。
- --base 对比=PNG 字节 sha256 精确对比。开发期探针实证（2026-12-06）：
  同内容双截图字节稳定（budget 与否皆同 sha），内容变更即变——
  --virtual-time-budget=4000 保留（JS/动画确定性快进）；capture 走
  procs.run_tree（R-AQ：subprocess.run 调用站点全库只许 procs.py）。
- 截图字节对字体渲染/时间敏感的页面（如含随机化内容的 canvas）可能
  如实报 diff——判读留人/多模态，工具不装「像素近似即相等」的假门。
- capture 必须一次性隔离配置档（--user-data-dir 指向产物旁
  <png>.profile，用后即删）：无此参数 headless Edge 默认挂用户配置档
  ——与用户正在使用的交互式 Edge 抢配置档锁→挂起→90s 超时实录
  （#369 push 门禁两次被挡的根因；隔离后截图与用户浏览器会话完全
  解耦，hermetic）。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from . import procs

DEFAULT_VIEWPORTS = "1440x900,2048x1320"
DEFAULT_TIMEOUT_S = 90
MANIFEST_NAME = "visualcheck.json"
STANDARD_FACES = ("report.html", "fusion.html", "tour.html", "chain/index.html")
_VIRTUAL_TIME_BUDGET_MS = 4000

_EDGE_KNOWN_PATHS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def find_edge() -> str | None:
    """浏览器发现：VRP_EDGE_BIN 覆写 > 已知 Edge 安装路径 > PATH。"""
    override = os.environ.get("VRP_EDGE_BIN")
    if override:
        return override
    for candidate in _EDGE_KNOWN_PATHS:
        if Path(candidate).is_file():
            return candidate
    for name in ("msedge", "chromium", "google-chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def parse_viewports(spec: str) -> list[tuple[int, int]]:
    """视口串解析："1440x900,2048x1320" → [(1440, 900), (2048, 1320)]。"""
    viewports: list[tuple[int, int]] = []
    for chunk in spec.split(","):
        text = chunk.strip().lower()
        width_text, sep, height_text = text.partition("x")
        if not sep or not width_text.strip().isdigit() or not height_text.strip().isdigit():
            raise ValueError(f"invalid viewport {text!r} - expected WxH, e.g. 1440x900")
        width, height = int(width_text), int(height_text)
        if width <= 0 or height <= 0:
            raise ValueError(f"invalid viewport {text!r} - dimensions must be positive")
        viewports.append((width, height))
    if not viewports:
        raise ValueError("empty viewport spec")
    return viewports


def viewport_label(size: tuple[int, int]) -> str:
    return f"{size[0]}x{size[1]}"


def capture_png(
    edge_bin: str,
    html_path: Path,
    out_png: Path,
    size: tuple[int, int],
    timeout_s: int = DEFAULT_TIMEOUT_S,
) -> dict:
    """单页单视口截图（headless Chromium 系）；返回 {png, sha256, bytes}。

    失败抛 RuntimeError（rc/缺文件+stderr 尾行）；预删旧图防陈旧冒充。
    """
    if out_png.exists():
        out_png.unlink()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    profile_dir = out_png.parent / f"{out_png.name}.profile"
    if profile_dir.exists():
        shutil.rmtree(profile_dir, ignore_errors=True)
    cmd = [
        edge_bin,
        "--headless",
        "--disable-gpu",
        "--hide-scrollbars",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        f"--window-size={size[0]},{size[1]}",
        f"--virtual-time-budget={_VIRTUAL_TIME_BUDGET_MS}",
        f"--screenshot={out_png}",
        html_path.resolve().as_uri(),
    ]
    try:
        proc = procs.run_tree(cmd, timeout=timeout_s)
    finally:
        shutil.rmtree(profile_dir, ignore_errors=True)
    if proc["returncode"] != 0 or not out_png.is_file():
        stderr_tail = (proc.get("stderr") or "").strip().splitlines()
        detail = stderr_tail[-1] if stderr_tail else "no stderr"
        raise RuntimeError(
            f"browser capture failed for {html_path.name} (rc={proc['returncode']}): {detail}"
        )
    data = out_png.read_bytes()
    return {
        "png": out_png.name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
    }


def _manifest_index(manifest: dict) -> dict:
    """manifest → {(page, viewport): sha256} 平面索引。"""
    flat: dict = {}
    for page in manifest.get("pages", []):
        page_name = page.get("page", "")
        for cap in page.get("captures", []):
            flat[(page_name, cap.get("viewport", ""))] = cap.get("sha256", "")
    return flat


def compare_manifests(current: dict, base: dict) -> dict:
    """两 manifest 对比（纯函数）：identical/diff/missing_in_base/missing_in_current 四分类。"""
    cur = _manifest_index(current)
    old = _manifest_index(base)
    identical: list[dict] = []
    diff: list[dict] = []
    missing_in_base: list[dict] = []
    missing_in_current: list[dict] = []
    for key in sorted(set(cur) | set(old)):
        page, viewport = key
        if key not in old:
            missing_in_base.append({"page": page, "viewport": viewport})
        elif key not in cur:
            missing_in_current.append({"page": page, "viewport": viewport})
        elif cur[key] == old[key]:
            identical.append({"page": page, "viewport": viewport})
        else:
            diff.append({"page": page, "viewport": viewport})
    clean = not diff and not missing_in_base and not missing_in_current
    return {
        "status": "identical" if clean else "diff",
        "identical": identical,
        "diff": diff,
        "missing_in_base": missing_in_base,
        "missing_in_current": missing_in_current,
    }


def run_visualcheck(
    repo: Path,
    out_dir: Path | None = None,
    viewports: str = DEFAULT_VIEWPORTS,
    base_dir: Path | None = None,
    timeout_s: int = DEFAULT_TIMEOUT_S,
) -> dict:
    """主入口：标准面自动发现 → 逐页逐视口截图 → manifest 落盘 → 可选基线对比。

    返回 status ∈ {ok, diff, skipped}；CLI 侧 ok→rc 0，diff/skipped→rc 1。
    """
    repo = Path(repo)
    report_dir = repo / ".vrp" / "report"
    faces = [report_dir / rel for rel in STANDARD_FACES if (report_dir / rel).is_file()]
    if not faces:
        raise RuntimeError(f"no standard report pages found under {report_dir} - run 'vrp report' first")
    sizes = parse_viewports(viewports)
    out_dir = Path(out_dir) if out_dir else repo / ".vrp" / "visualcheck"
    if base_dir is not None and Path(base_dir).resolve() == out_dir.resolve():
        raise ValueError("base dir must differ from out dir (baseline would overwrite itself)")
    base_dir = Path(base_dir) if base_dir else None

    edge = find_edge()
    if edge is None:
        return {
            "status": "skipped",
            "reason": "edge browser not found - set VRP_EDGE_BIN to a Chromium-based browser",
            "report_dir": str(report_dir),
            "out_dir": str(out_dir),
            "captured": 0,
            "pages": [],
        }

    out_dir.mkdir(parents=True, exist_ok=True)
    pages: list[dict] = []
    captured = 0
    for face in faces:
        rel = face.relative_to(report_dir).as_posix()
        stem = face.stem if face.parent == report_dir else f"{face.parent.name}-{face.stem}"
        captures: list[dict] = []
        for size in sizes:
            label = viewport_label(size)
            cap = capture_png(edge, face, out_dir / f"{stem}.{label}.png", size, timeout_s)
            captures.append({"viewport": label, **cap})
            captured += 1
        pages.append({"page": rel, "captures": captures})
    manifest = {
        "browser": Path(edge).name,
        "viewports": [viewport_label(s) for s in sizes],
        "pages": pages,
    }
    (out_dir / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    result: dict = {
        "status": "ok",
        "report_dir": str(report_dir),
        "out_dir": str(out_dir),
        "captured": captured,
        "pages": pages,
    }
    if base_dir is not None:
        base_manifest_path = base_dir / MANIFEST_NAME
        if not base_manifest_path.is_file():
            raise RuntimeError(f"baseline manifest not found: {base_manifest_path}")
        base_manifest = json.loads(base_manifest_path.read_text(encoding="utf-8"))
        comparison = compare_manifests(manifest, base_manifest)
        result["comparison"] = comparison
        if comparison["status"] != "identical":
            result["status"] = "diff"
    return result

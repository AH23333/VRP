"""U14：`vrp docs`——随包捆绑文档的本地只读浏览（零网络）。

docs/ 经 pyproject package-dir 映射为 vrp.docs 包打入 wheel；本模块提供
解析根目录 / 列清单 / 读单篇三层读面，CLI 挂载见 cli.cmd_docs。

解析顺序（resolve_docs_root）：
1. `from . import docs` 命中——装机态（site-packages/vrp/docs），用其 __file__ 定位；
2. 源码树回退——vrp 包旁的 docs/（开发态直跑/pytest，未安装时 vrp.docs 不可导入）。
"""

from __future__ import annotations

from pathlib import Path

# 列表稳定序：相对路径 posix 风格字典序
_EXTS = (".md",)


class DocsNotFoundError(LookupError):
    """doc not found——消息 ASCII 英文（exception 面红线）。"""


def resolve_docs_root() -> Path:
    """定位捆绑文档根目录（装机包优先，源码树回退）。"""
    try:
        from . import docs as _bundled
    except ImportError:
        _bundled = None
    if _bundled is not None and _bundled.__file__:
        root = Path(_bundled.__file__).resolve().parent
        if (root / "README.md").is_file():
            return root
    # 源码树回退：vrp/docs_cmd.py 的上两级旁的 docs/
    root = Path(__file__).resolve().parent.parent / "docs"
    if (root / "README.md").is_file():
        return root
    raise DocsNotFoundError(
        "bundled docs not found: expected vrp.docs package (wheel install)"
        " or 'docs/' next to the vrp package (source tree)"
    )


def list_docs(root: Path | None = None) -> list[dict]:
    """列出捆绑文档：[{path, bytes}]，path 为相对根的 posix 风格路径，字典序。"""
    root = root if root is not None else resolve_docs_root()
    items: list[dict] = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in _EXTS:
            rel = p.relative_to(root).as_posix()
            items.append({"path": rel, "bytes": p.stat().st_size})
    items.sort(key=lambda it: it["path"])
    return items


def _match(root: Path, name: str) -> Path:
    """名字解析：先精确相对路径，再唯一文件名兜底。"""
    cand = root / name
    if cand.is_file():
        return cand
    # 名字可能带 Windows 分隔符——统一 posix 后再试
    cand = root / name.replace("\\", "/")
    if cand.is_file():
        return cand
    # 唯一文件名兜底（跨目录引用免输全路径）
    stem_hits = [p for p in root.rglob(Path(name).name) if p.is_file()]
    if len(stem_hits) == 1:
        return stem_hits[0]
    if len(stem_hits) > 1:
        listed = ", ".join(p.relative_to(root).as_posix() for p in sorted(stem_hits))
        raise DocsNotFoundError(f"ambiguous doc name: {name} matches multiple files: {listed}")
    raise DocsNotFoundError(f"doc not found: {name}")


def read_doc(name: str, root: Path | None = None) -> dict:
    """读单篇文档：{path, bytes, content}。"""
    root = root if root is not None else resolve_docs_root()
    p = _match(root, name)
    rel = p.relative_to(root).as_posix()
    return {"path": rel, "bytes": p.stat().st_size, "content": p.read_text(encoding="utf-8")}


def render_text(items: list[dict], root: Path) -> str:
    """人读面列表：根路径 + 逐行 path (bytes)。"""
    lines = [f"bundled docs root: {root}", f"{len(items)} docs (offline, read-only):"]
    for it in items:
        lines.append(f"  {it['path']}  ({it['bytes']} bytes)")
    lines.append("read one: vrp docs <path-or-filename>")
    return "\n".join(lines) + "\n"

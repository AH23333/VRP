"""U14 `vrp docs` 测试：解析根目录、清单完整性、名字解析三级、CLI 接线与 JSON 面。"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vrp import docs_cmd  # noqa: E402
from vrp.cli import main  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_ROOT = REPO_ROOT / "docs"


def test_resolve_docs_root_hits_source_tree():
    # 开发态（未装机）：`from . import docs` 不可导入 → 源码树回退命中
    root = docs_cmd.resolve_docs_root()
    assert root.name == "docs"
    assert (root / "README.md").is_file()


def test_list_docs_complete_and_sorted():
    items = docs_cmd.list_docs()
    paths = [it["path"] for it in items]
    assert paths == sorted(paths), "list must be sorted by posix path"
    assert "README.md" in paths
    assert "交接文档.md" in paths
    assert all(p.endswith(".md") for p in paths)
    assert all(it["bytes"] > 0 for it in items)


def test_list_docs_matches_tree():
    # 清单与 docs/ 树上的 md 文件一一对应（__init__.py 非 md 不入列）
    tree = {p.relative_to(DOCS_ROOT).as_posix() for p in DOCS_ROOT.rglob("*.md")}
    listed = {it["path"] for it in docs_cmd.list_docs()}
    assert listed == tree


def test_read_doc_by_relpath():
    doc = docs_cmd.read_doc("README.md")
    assert doc["path"] == "README.md"
    assert doc["bytes"] == (DOCS_ROOT / "README.md").stat().st_size
    assert doc["content"].strip()


def test_read_doc_by_subdir_relpath():
    doc = docs_cmd.read_doc("契约/schema版本承诺.md")
    assert doc["path"] == "契约/schema版本承诺.md"
    assert "schema" in doc["content"].lower()


def test_read_doc_by_unique_filename():
    # 唯一文件名兜底：免输目录全路径
    doc = docs_cmd.read_doc("踩坑历史.md")
    assert doc["path"] == "踩坑历史.md"


def test_read_doc_not_found():
    with pytest.raises(docs_cmd.DocsNotFoundError, match="doc not found: zzz-nope.md"):
        docs_cmd.read_doc("zzz-nope.md")


def test_cli_list(capsys):
    assert main(["docs"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("bundled docs root:")
    assert "README.md" in out
    assert "offline, read-only" in out


def test_cli_read(capsys):
    assert main(["docs", "README.md"]) == 0
    out = capsys.readouterr().out
    assert out.strip() == (DOCS_ROOT / "README.md").read_text(encoding="utf-8").strip()


def test_cli_json_list(capsys):
    assert main(["docs", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == len(payload["files"])
    assert any(it["path"] == "README.md" for it in payload["files"])


def test_cli_json_read(capsys):
    assert main(["docs", "README.md", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["path"] == "README.md"
    assert payload["content"].strip()
    assert payload["bytes"] > 0


def test_cli_not_found_rc1(capsys):
    assert main(["docs", "zzz-nope.md"]) == 1
    captured = capsys.readouterr()
    assert "error: doc not found: zzz-nope.md" in captured.err


def test_readme_has_docs_row():
    # Face E 变体：README 命令表必须有 docs 行（计数守卫在 test_completion 钉总数）
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "| `docs` |" in readme

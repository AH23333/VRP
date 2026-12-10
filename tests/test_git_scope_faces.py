"""git_scope 穿线面（#349 批）：评估/报告/lint 七面真 git 仓裁决测试。

七面（s0_precheck.content_repo_probe/census_fallback、assess._scan_exts、
complexity.run_complexity、secrets.scan_worktree、doclint._scan_docs、
mdcode.iter_md_files）共享一套 git fixture：gitignored 文件不计，
untracked-not-ignored 计入。非 git 仓 None 回退全量行为零变化由既有
tmp_path 测试群覆盖（fixture 兼容红线）+ 本文件显式 monkeypatch None 面。
"""

from __future__ import annotations

from pathlib import Path

from tests.git_helpers import _git, _init_repo
from vrp import (
    assess,
    complexity,
    doclint,
    mdcode,
    s0_precheck,
    secrets,
)


def _face_repo(tmp_path) -> Path:
    """共享 fixture 仓：tracked 2 + untracked 1 计入；ignored 4 不计。"""
    repo = _init_repo(tmp_path / "r")
    (repo / ".gitignore").write_text(
        "ignored_dir/\nignored.py\nignored_doc.md\n", encoding="utf-8"
    )
    (repo / "a.py").write_text("def tracked():\n    pass\n", encoding="utf-8")
    (repo / "doc.md").write_text("# doc\n", encoding="utf-8")
    (repo / "b.py").write_text("def untracked():\n    pass\n", encoding="utf-8")
    (repo / "ignored.py").write_text("def ignored():\n    pass\n", encoding="utf-8")
    (repo / "ignored_doc.md").write_text("# ignored doc\n", encoding="utf-8")
    ig = repo / "ignored_dir"
    ig.mkdir()
    (ig / "c.py").write_text("def ignored_sub():\n    pass\n", encoding="utf-8")
    _git(repo, "add", ".gitignore", "a.py", "doc.md")
    return repo


def test_content_repo_probe_excludes_ignored(tmp_path):
    repo = _face_repo(tmp_path)
    probe = s0_precheck.content_repo_probe(repo)
    # 计入：.gitignore, a.py, doc.md, b.py = 4；ignored 3 文件不计
    assert probe["total_files"] == 4
    assert probe["content_files"] == 1  # doc.md
    assert probe["source_files"] == 2  # a.py + b.py


def test_census_fallback_excludes_ignored(tmp_path):
    repo = _face_repo(tmp_path)
    census = s0_precheck.census_fallback(repo)
    langs = {lang["name"]: lang["files"] for lang in census["languages"]}
    assert langs.get("Python") == 2  # a.py + b.py


def test_assess_scan_exts_excludes_ignored(tmp_path):
    repo = _face_repo(tmp_path)
    ext_counts, total = assess._scan_exts(repo)
    assert total == 4
    assert ext_counts[".py"] == 2
    assert ext_counts[".md"] == 1


def test_complexity_walk_excludes_ignored(tmp_path):
    repo = _face_repo(tmp_path)
    result = complexity.run_complexity(repo)
    assert result["summary"]["py_files"] == 2
    files = {r["file"] for r in result["functions"]}
    assert all("ignored" not in f for f in files)


def test_secrets_worktree_excludes_ignored(tmp_path):
    repo = _face_repo(tmp_path)
    worktree = secrets.scan_worktree(repo)
    assert worktree["scanned_files"] == 4
    assert worktree["skipped_ignored"] == 3
    assert worktree["hits"] == []


def test_doclint_scan_docs_excludes_ignored(tmp_path):
    repo = _face_repo(tmp_path)
    docs = doclint._scan_docs(repo)
    assert [d.name for d in docs] == ["doc.md"]


def test_mdcode_iter_md_files_excludes_ignored(tmp_path):
    repo = _face_repo(tmp_path)
    mds = mdcode.iter_md_files(repo)
    assert [m.name for m in mds] == ["doc.md"]


def test_faces_fallback_full_walk_when_git_scope_none(tmp_path, monkeypatch):
    """git_scope None 契约（非 git 仓同路径）：七面全量 walk 行为零变化。"""
    repo = _face_repo(tmp_path)
    for mod in (s0_precheck, assess, complexity, secrets, doclint, mdcode):
        monkeypatch.setattr(mod, "not_ignored_files", lambda repo: None)
    probe = s0_precheck.content_repo_probe(repo)
    assert probe["total_files"] == 7  # 4 计入 + ignored 3
    _ext_counts, total = assess._scan_exts(repo)
    assert total == 7
    result = complexity.run_complexity(repo)
    assert result["summary"]["py_files"] == 4
    worktree = secrets.scan_worktree(repo)
    assert worktree["scanned_files"] == 7
    assert worktree["skipped_ignored"] == 0
    docs = doclint._scan_docs(repo)
    assert sorted(d.name for d in docs) == ["doc.md", "ignored_doc.md"]
    mds = mdcode.iter_md_files(repo)
    assert sorted(m.name for m in mds) == ["doc.md", "ignored_doc.md"]

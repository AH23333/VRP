"""git_scope 穿线面（#350 批）：s7 引擎 17 walk 的真 git 仓裁决测试。

三组变换形态各取代表：group A（12 引擎同型：deadline→rel→过滤）取
scan_java；group B（c/objc append 型）取 scan_c；group C（clj/ocaml/r
rel_dir 型）取 scan_ocaml+r（r 含 DESCRIPTION 分支第二过滤点——ignored
目录的 DESCRIPTION 不注册包名）。非 git 仓 None 回退由既有引擎测试群
覆盖（719 例 tmp_path fixture）。
"""

from __future__ import annotations

from pathlib import Path

from vrp.s7_enforce_c import scan_c
from vrp.s7_enforce_java import scan_java
from vrp.s7_enforce_ocaml import scan_ocaml
from vrp.s7_enforce_r import scan_r

from tests.git_helpers import _git, _init_repo


def test_scan_java_excludes_ignored(tmp_path):
    repo = _init_repo(tmp_path)
    (repo / ".gitignore").write_text("ignored/\nIgnored.java\n", encoding="utf-8")
    (repo / "Tracked.java").write_text("package com.example;\n", encoding="utf-8")
    (repo / "Untracked.java").write_text("package com.example;\n", encoding="utf-8")
    (repo / "Ignored.java").write_text("package com.example;\n", encoding="utf-8")
    ig = repo / "ignored"
    ig.mkdir()
    (ig / "Nested.java").write_text("package com.example;\n", encoding="utf-8")
    _git(repo, "add", "-A")
    file_pkg, import_rows, files_scanned, tests_excluded, timed_out = scan_java(repo)
    assert not timed_out
    assert set(file_pkg) == {"Tracked.java", "Untracked.java"}
    assert files_scanned == 2


def test_scan_c_excludes_ignored(tmp_path):
    repo = _init_repo(tmp_path)
    (repo / ".gitignore").write_text("ignored/\nignored.c\n", encoding="utf-8")
    (repo / "tracked.c").write_text('#include "x.h"\n', encoding="utf-8")
    (repo / "untracked.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
    (repo / "ignored.c").write_text('#include "y.h"\n', encoding="utf-8")
    ig = repo / "ignored"
    ig.mkdir()
    (ig / "nested.c").write_text("#include <stdio.h>\n", encoding="utf-8")
    _git(repo, "add", "-A")
    c_files, include_rows, files_scanned, tests_excluded, timed_out = scan_c(repo)
    assert not timed_out
    assert c_files == ["tracked.c", "untracked.c"]


def test_scan_ocaml_excludes_ignored(tmp_path):
    repo = _init_repo(tmp_path)
    (repo / ".gitignore").write_text("ignored/\nignored.ml\n", encoding="utf-8")
    (repo / "tracked.ml").write_text("let x = 1\n", encoding="utf-8")
    (repo / "ignored.ml").write_text("let y = 2\n", encoding="utf-8")
    ig = repo / "ignored"
    ig.mkdir()
    (ig / "nested.ml").write_text("let z = 3\n", encoding="utf-8")
    _git(repo, "add", "-A")
    file_set, ref_rows, files_scanned, tests_excluded, timed_out = scan_ocaml(repo)
    assert not timed_out
    assert file_set == {"tracked.ml"}


def test_scan_r_excludes_ignored_incl_description(tmp_path):
    repo = _init_repo(tmp_path)
    (repo / ".gitignore").write_text("ignored/\nignored.R\n", encoding="utf-8")
    (repo / "tracked.R").write_text("x <- 1\n", encoding="utf-8")
    (repo / "ignored.R").write_text("y <- 2\n", encoding="utf-8")
    ig = repo / "ignored"
    ig.mkdir()
    (ig / "nested.R").write_text("z <- 3\n", encoding="utf-8")
    (ig / "DESCRIPTION").write_text("Package: vendoredpkg\n", encoding="utf-8")
    _git(repo, "add", "-A")
    result = scan_r(repo)
    file_set, ref_rows, package_dirs, files_scanned, tests_excluded, timed_out = result
    assert not timed_out
    assert file_set == {"tracked.R"}
    assert package_dirs == {}  # ignored DESCRIPTION 不注册包名

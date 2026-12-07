"""--exclude 批（GMH 外部仓实战实证：docs 生成 HTML 占 findings 92%——
生成物不排除，risk concentration 被 26% 级假热点污染）。

钉面：gitignore 子集语义表（无斜杠任意层/有斜杠锚定/** 三形态/单星不跨
斜杠/?单字符/regex 字面转义/反斜杠归一/尾斜杠目录形态）、compile_excludes
None 契约（空输入零过滤零面变化）、jscpd_ignore minimatch 方言、四文件面
引擎排除行级裁剪与审计计数、CLI --exclude append 接线与 result["exclude"]。
"""

import json
import sqlite3
from pathlib import Path

from vrp import cli
from vrp.excludes import ExcludeFilter, compile_excludes

SCHEMA = Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql"

RISKY = "import os\n\n\ndef f():\n    eval('x')\n    os.system('ls')\n"


def _write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ---------- 编译器语义（gitignore 子集） ----------


def test_unanchored_basename_matches_any_level():
    f = compile_excludes(["*.html"])
    assert f is not None
    assert f.match("a.html")
    assert f.match("docs/a.html")
    assert f.match("docs/x/a.html")
    assert not f.match("a.htm")
    assert not f.match("a.html.bak")


def test_anchored_pattern_is_root_relative():
    f = compile_excludes(["docs/*.html"])
    assert f.match("docs/a.html")
    assert not f.match("docs/x/a.html")
    assert not f.match("a.html")


def test_trailing_double_star_excludes_whole_tree():
    f = compile_excludes(["docs/**"])
    assert f.match("docs/a.py")
    assert f.match("docs/x/b.py")
    assert not f.match("docs")
    assert not f.match("x/docs/a.py")


def test_double_star_slash_prefix_zero_or_more_dirs():
    f = compile_excludes(["**/*.html"])
    assert f.match("a.html")
    assert f.match("x/a.html")
    assert f.match("x/y/a.html")


def test_mid_double_star_zero_or_more_middle_dirs():
    f = compile_excludes(["docs/**/*.html"])
    assert f.match("docs/a.html")
    assert f.match("docs/x/a.html")
    assert f.match("docs/x/y/a.html")
    assert not f.match("other/a.html")


def test_single_star_does_not_cross_slash_when_anchored():
    f = compile_excludes(["docs/*"])
    assert f.match("docs/a.py")
    assert not f.match("docs/x/b.py")


def test_question_mark_single_char():
    f = compile_excludes(["a?.py"])
    assert f.match("ab.py")
    assert not f.match("abc.py")
    assert not f.match("a.py")


def test_regex_chars_are_literal():
    f = compile_excludes(["a.b/c.py"])
    assert f.match("a.b/c.py")
    assert not f.match("axb/c.py")


def test_multiple_patterns_or():
    f = compile_excludes(["docs/**", "*.min.js"])
    assert f.match("docs/a.py")
    assert f.match("dist/x.min.js")
    assert not f.match("src/a.py")


def test_backslash_input_normalized():
    """Windows 路径分隔习惯输入（docs\\**）与 posix 形态同语义。"""
    f = compile_excludes(["docs\\**"])
    assert f is not None
    assert f.match("docs/a.py")
    assert not f.match("src/a.py")
    g = compile_excludes(["docs\\*.html"])
    assert g is not None
    assert g.match("docs/a.html")
    assert not g.match("docs/x/a.html")


def test_trailing_slash_dir_form_is_tree_exclude():
    f = compile_excludes(["docs/"])
    assert f is not None
    assert f.match("docs/a.py")
    assert f.match("docs/x/b.py")
    assert not f.match("x/docs/a.py")


def test_compile_excludes_none_contract():
    """空/全空白/纯斜杠 → None：调用方零过滤零开销，结果面零变化。"""
    assert compile_excludes(None) is None
    assert compile_excludes([]) is None
    assert compile_excludes(["", "   "]) is None
    assert compile_excludes(["/"]) is None
    f = compile_excludes(["", "docs/**", "  "])
    assert f is not None
    assert f.patterns == ("docs/**",)


def test_jscpd_ignore_minimatch_dialect():
    """jscpd --ignore 值：无斜杠模式加 **/ 前缀（minimatch 无斜杠不递归），
    含斜杠模式 gitignore 形态原生兼容；空过滤器 → None。"""
    f = ExcludeFilter(["*.html", "docs/**", "a?.py"])
    assert f.jscpd_ignore == "**/*.html,docs/**,**/a?.py"
    assert ExcludeFilter([]).jscpd_ignore is None


def test_patterns_property_preserves_normalized_originals():
    f = ExcludeFilter(["docs\\**", " ", "*.min.js"])
    assert f.patterns == ("docs/**", "*.min.js")


# ---------- #283 深挖：段中双星/前导斜杠/串尾锚/双斜杠 ----------
# 规格源：真 git check-ignore --no-index 实测（man gitignore 字面与
# wildmatch 实现不符处以实测为准——a**/b 跨层、a** 含本体）。


def test_mid_segment_double_star_degrades_to_single_star():
    """段中 "**"（后随非斜杠非串尾）git 实测退化单星不跨 "/"——
    docs/a**b 不得命中 docs/a/b（过宽会静默吞 finding，最危险失败方向）；
    a/**b 单层；**b 任意层 basename（三者同属唯一退化格）。"""
    f = compile_excludes(["docs/a**b"])
    assert f is not None
    assert f.match("docs/aXb")
    assert f.match("docs/axxb")
    assert not f.match("docs/a/b")
    assert not f.match("docs/a/b/c")
    g = compile_excludes(["a/**b"])
    assert g is not None
    assert g.match("a/xb")
    assert not g.match("a/x/yb")
    assert not g.match("ab")
    assert not g.match("axb")
    h = compile_excludes(["**b"])
    assert h is not None
    assert h.match("b")
    assert h.match("xb")
    assert h.match("x/b")
    assert h.match("x/yb")


def test_leading_double_star_slash_form_crosses_layers():
    """a**/b git 实测跨层（a/b True/aX/b True/aX/Y/b True/xa/b False）——
    "**/" 后随斜杠时零或多层语义；prev 非段界不吞斜杠（斜杠保留字面）。"""
    f = compile_excludes(["a**/b"])
    assert f is not None
    assert f.match("a/b")
    assert f.match("aX/b")
    assert f.match("aX/Y/b")
    assert not f.match("xa/b")


def test_trailing_double_star_prev_nonboundary_includes_self():
    """a** git 实测跨层含本体（等价 ^a.*：a True/a/b True/xa/b False）；
    对照 a/** 不含本体 a——prev 侧斜杠是否已消耗自然区分。"""
    f = compile_excludes(["a**"])
    assert f is not None
    assert f.match("a")
    assert f.match("aX")
    assert f.match("axx")
    assert f.match("a/b")
    assert not f.match("xa/b")
    g = compile_excludes(["a/**"])
    assert g is not None
    assert g.match("a/b")
    assert g.match("a/b/c")
    assert not g.match("a")
    assert not g.match("xa/b")


def test_leading_slash_anchor_normalized():
    """/docs/**（gitignore 锚定习惯写法）不得静默失效（git 实测
    docs/a.html True/src False/x/docs False）；/docs 锚定根单段（子集
    语义：无目录隐含内容——全树排除须显式 /**，与裸名 basename 对称）；
    patterns 保留前导 / 原样（引擎原生面）。"""
    f = compile_excludes(["/docs/**"])
    assert f is not None
    assert f.match("docs/a.html")
    assert f.match("docs/x/a.html")
    assert not f.match("src/a.html")
    assert not f.match("x/docs/a.html")
    g = compile_excludes(["/docs"])
    assert g is not None
    assert g.match("docs")
    assert not g.match("x/docs")
    assert not g.match("docs/a.py")
    assert g.patterns == ("/docs",)


def test_consecutive_slashes_folded():
    """连续 "/" 折叠（docs//、a//b 笔误容错）——超出 git 的容错改进
    （git 实测 docs// 静默失效全 False）；折叠后同 docs/ 全树排除。"""
    f = compile_excludes(["docs//"])
    assert f is not None
    assert f.match("docs/a.py")
    assert f.match("docs/x/b.py")
    assert not f.match("src/a.py")
    g = compile_excludes(["a//b.txt"])
    assert g is not None
    assert g.match("a/b.txt")
    assert not g.match("a/x/b.txt")


def test_trailing_newline_path_not_matched():
    r"""\Z 严格串尾：含尾换行路径不因 $ 的换行前匹配语义误命中。"""
    f = compile_excludes(["docs/*.html", "*.log"])
    assert f is not None
    assert f.match("docs/a.html")
    assert not f.match("docs/a.html\n")
    assert not f.match("x/a.log\n")


def test_jscpd_ignore_strips_leading_slash():
    """minimatch 匹配仓相对路径——前导 "/" 剥除（/docs/** → docs/**）。"""
    f = ExcludeFilter(["/docs/**", "*.html"])
    assert f.jscpd_ignore == "docs/**,**/*.html"


# ---------- 引擎穿线：排除行级裁剪 + 审计计数 ----------


def test_secscan_excludes_file_face(facts_db, tmp_path):
    from vrp.s2_secscan import FINDINGS_SOURCE, scan

    _write(tmp_path, "src/app.py", RISKY)
    _write(tmp_path, "docs/gen.py", RISKY)

    baseline = scan(facts_db, tmp_path)
    assert baseline["files_scanned"] == 2
    assert "skipped_exclude" not in baseline  # 无 exclude：面零变化

    excluded = scan(facts_db, tmp_path, exclude=compile_excludes(["docs/**"]))
    assert excluded["files_scanned"] == 1
    assert excluded["skipped_exclude"] == 1
    rows = facts_db.execute(
        "SELECT DISTINCT file_path FROM findings WHERE source = ?", (FINDINGS_SOURCE,)
    ).fetchall()
    assert [r[0] for r in rows] == ["src/app.py"]


def test_bandit_targets_excludes(tmp_path):
    from vrp.s2_bandit import _targets

    _write(tmp_path, "src/app.py", RISKY)
    _write(tmp_path, "docs/gen.py", RISKY)

    chunks, skipped_test, skipped_exclude, skipped_ignored = _targets(tmp_path)
    assert skipped_exclude == 0
    assert skipped_ignored == 0  # 非 git 仓：git_scope 回退全量（dogfood 2026-12-07）
    assert sum(len(c) for c in chunks) == 2

    chunks, skipped_test, skipped_exclude, skipped_ignored = _targets(tmp_path, compile_excludes(["docs/**"]))
    assert skipped_exclude == 1
    assert skipped_ignored == 0
    assert [p.relative_to(tmp_path).as_posix() for c in chunks for p in c] == ["src/app.py"]


def test_bandit_scan_excludes_chunk_face(facts_db, tmp_path, monkeypatch):
    """exclude 面=目标集裁剪：被排除文件不进 bandit argv——罐头 run_tree
    断言收到的目标仅 src/app.py，skipped_exclude 审计可见。"""
    from vrp import s2_bandit

    _write(tmp_path, "src/app.py", RISKY)
    _write(tmp_path, "docs/gen.py", RISKY)

    seen_targets: list[list[str]] = []

    def fake_run_tree(argv, timeout=None):
        seen_targets.append([a for a in argv[4:]])  # bandit -f json -q <targets...>
        return {
            "returncode": 1,
            "timed_out": False,
            "stdout": json.dumps({"results": [], "errors": []}),
            "stderr": "",
        }

    monkeypatch.setattr(s2_bandit, "find_bandit", lambda: "fake-bandit")
    monkeypatch.setattr("vrp.git_scope.not_ignored_files", lambda repo: None)
    monkeypatch.setattr(s2_bandit.procs, "run_tree", fake_run_tree)

    result = s2_bandit.scan(facts_db, tmp_path, exclude=compile_excludes(["docs/**"]))
    assert result["files_scanned"] == 1
    assert result["skipped_exclude"] == 1
    assert len(seen_targets) == 1
    assert [Path(t).relative_to(tmp_path).as_posix() for t in seen_targets[0]] == ["src/app.py"]

    plain = s2_bandit.scan(facts_db, tmp_path)
    assert plain["files_scanned"] == 2
    assert "skipped_exclude" not in plain


def test_astgrep_excludes_matches(facts_db, tmp_path, monkeypatch):
    from vrp import s2_astgrep

    _write(tmp_path, "src/app.py", RISKY)
    _write(tmp_path, "docs/gen.py", RISKY)
    n_rules = len(list(s2_astgrep.RULES_DIR.glob("*.yml")))
    assert n_rules >= 1

    def fake_run_rule(bin_path, rule_file, scan_root):
        return [
            {"file": str(tmp_path / "src" / "app.py"), "range": {"start": {"line": 4}, "end": {"line": 4}}, "text": "eval", "language": "py", "severity": "error", "note": ""},
            {"file": str(tmp_path / "docs" / "gen.py"), "range": {"start": {"line": 4}, "end": {"line": 4}}, "text": "eval", "language": "py", "severity": "error", "note": ""},
        ]

    monkeypatch.setattr(s2_astgrep, "run_rule", fake_run_rule)

    baseline = s2_astgrep.scan(facts_db, tmp_path, bin_path="fake-sg")
    assert baseline["total"] == 2 * n_rules  # 每规则两命中
    assert "excluded" not in baseline

    excluded = s2_astgrep.scan(
        facts_db, tmp_path, bin_path="fake-sg", exclude=compile_excludes(["docs/**"])
    )
    assert excluded["excluded"] == n_rules
    assert excluded["total"] == baseline["total"] - excluded["excluded"]
    rows = facts_db.execute(
        "SELECT DISTINCT file_path FROM findings WHERE source = ?", (s2_astgrep.FINDINGS_SOURCE,)
    ).fetchall()
    assert [r[0] for r in rows] == ["src/app.py"]


def test_jscpd_run_ignore_flag_passed(tmp_path, monkeypatch):
    """belt：jscpd --ignore 原生面——argv 含 --ignore+minimatch 方言值；
    无 exclude 时 argv 零变化。"""
    from vrp.s2_jscpd import run_jscpd

    captured = {}

    def fake_run_tree(argv, timeout=None):
        captured["argv"] = list(argv)
        return {"returncode": 1, "timed_out": False, "stdout": "", "stderr": ""}

    monkeypatch.setattr("vrp.s2_jscpd.procs.run_tree", fake_run_tree)
    assert run_jscpd("fake-bin", tmp_path, ignore="**/*.html,docs/**") is None
    argv = captured["argv"]
    i = argv.index("--ignore")
    assert argv[i + 1] == "**/*.html,docs/**"

    assert run_jscpd("fake-bin", tmp_path) is None
    assert "--ignore" not in captured["argv"]


def test_jscpd_scan_post_filter_and_excluded_count(facts_db, tmp_path, monkeypatch):
    """suspenders：run_jscpd 漏网克隆由后置过滤兜底——stats["excluded"] 审计。"""
    from vrp import s2_jscpd

    clones = [
        {"first_file": "src/a.py", "first_line": 9, "first_end": 30, "second_file": "src/b.py",
         "second_line": 9, "second_end": 30, "lines": 22, "tokens": 210, "format": "python"},
        {"first_file": "docs/x.html", "first_line": 1, "first_end": 8, "second_file": "docs/y.html",
         "second_line": 1, "second_end": 8, "lines": 8, "tokens": 90, "format": "html"},
        {"first_file": "src/a.py", "first_line": 40, "first_end": 45, "second_file": "docs/y.html",
         "second_line": 40, "second_end": 45, "lines": 6, "tokens": 60, "format": "html"},
    ]
    monkeypatch.setattr(s2_jscpd, "find_jscpd", lambda: "fake-jscpd")
    monkeypatch.setattr(s2_jscpd, "run_jscpd", lambda bin_path, repo, ignore=None: clones)

    stats = s2_jscpd.scan(facts_db, tmp_path, exclude=compile_excludes(["docs/**"]))
    assert stats["jscpd"] == 1
    assert stats["excluded"] == 2  # 纯 docs 对 + src↔docs 混合对
    assert stats["ledger_rows"] >= 1
    rows = facts_db.execute(
        "SELECT DISTINCT file_path FROM findings WHERE source = ?", (s2_jscpd.SOURCE,)
    ).fetchall()
    assert [r[0] for r in rows] == ["src/a.py"]

    no_exclude = s2_jscpd.scan(facts_db, tmp_path)
    assert no_exclude["jscpd"] == 3
    assert "excluded" not in no_exclude


# ---------- CLI 接线 ----------


def _fresh_facts_db(repo: Path) -> None:
    """cmd_s2 前置面：repo/.vrp/facts.db 就位（引擎全 mock，仅过存在闸门）。"""
    db_path = repo / ".vrp" / "facts.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    try:
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
        con.commit()
    finally:
        con.close()


def test_parser_exclude_append_repeatable():
    parser = cli.build_parser()
    args = parser.parse_args(["s2", "repo", "--exclude", "docs/**", "--exclude", "*.min.js"])
    assert args.exclude == ["docs/**", "*.min.js"]
    args_default = parser.parse_args(["s2", "repo"])
    assert args_default.exclude is None


def test_cmd_s2_threads_exclude_and_audits(tmp_path, monkeypatch, capsys):
    """--exclude → ExcludeFilter 穿线四引擎（deadcode/p4 不穿）+ result["exclude"]
    审计面；无 --exclude 时各引擎收 None、结果面零变化。"""
    import types

    import vrp.s2_astgrep
    import vrp.s2_bandit
    import vrp.s2_deadcode
    import vrp.s2_jscpd
    import vrp.s2_p4
    import vrp.s2_secscan

    repo = tmp_path / "proj"
    repo.mkdir()
    _fresh_facts_db(repo)

    captured: dict[str, object] = {}

    def mk(name, ret):
        def _scan(*a, **kw):
            captured[name] = kw.get("exclude", "absent")
            return dict(ret)

        return _scan

    monkeypatch.setattr(vrp.s2_astgrep, "scan", mk("astgrep", {"total": 0, "anchored": 0, "rejected": 0, "per_rule": {}}))
    monkeypatch.setattr(vrp.s2_secscan, "scan", mk("secscan", {"total": 0, "anchored": 0, "reachable": 0, "per_rule": {}, "files_scanned": 0, "skipped_test": 0, "skipped_syntax": 0}))
    monkeypatch.setattr(vrp.s2_bandit, "scan", mk("bandit", {"total": 0, "anchored": 0, "per_rule": {}, "files_scanned": 0, "skipped_test": 0, "errors": 0}))
    monkeypatch.setattr(vrp.s2_deadcode, "scan", mk("deadcode", {"total": 0, "by_confidence": {}}))
    monkeypatch.setattr(vrp.s2_p4, "scan", mk("p4", {"knip": "skipped", "vulture": "skipped", "ledger_rows": 0}))
    monkeypatch.setattr(vrp.s2_jscpd, "scan", mk("jscpd", {"jscpd": "skipped", "ledger_rows": 0}))

    def run(exclude):
        capsys.readouterr()
        args = types.SimpleNamespace(repo=str(repo), exclude=exclude, json=True)
        rc = cli.cmd_s2(args)
        assert rc == 0
        return json.loads(capsys.readouterr().out)

    result = run(["docs/**", "*.min.js"])
    for name in ("astgrep", "secscan", "bandit", "jscpd"):
        filt = captured[name]
        assert isinstance(filt, ExcludeFilter), name
        assert filt.patterns == ("docs/**", "*.min.js"), name
    assert result["exclude"] == ["docs/**", "*.min.js"]

    captured.clear()
    result_plain = run(None)
    for name in ("astgrep", "secscan", "bandit", "jscpd"):
        assert captured[name] is None, name
    assert "exclude" not in result_plain

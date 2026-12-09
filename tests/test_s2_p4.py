import json
import sys
import time

from vrp import s2_p4
from vrp.s2_p4 import (
    _ingest_filter,
    cross_check,
    find_knip,
    find_vulture,
    knip_rows,
    ledger_category,
    parse_vulture_line,
    run_knip,
    run_vulture,
    scan,
)


def test_knip_rows_normalization():
    issues = [
        {
            "file": "src/a.ts",
            "exports": [{"name": "foo", "line": 10, "col": 1, "pos": 100}],
            "types": [{"name": "Foo", "line": 3, "col": 1, "pos": 20}],
            "files": [],
        },
        {
            "file": "package.json",
            "devDependencies": [{"name": "vitest"}],
            "files": [{"name": "scripts\\old.mjs"}],
        },
    ]
    rows = knip_rows(issues)
    assert rows == [
        {"kind": "unused-export", "file": "src/a.ts", "name": "foo", "line": 10},
        {"kind": "unused-type", "file": "src/a.ts", "name": "Foo", "line": 3},
        {"kind": "unused-dependency", "file": "package.json", "name": "vitest", "line": None},
        {"kind": "unused-file", "file": "scripts/old.mjs", "name": "", "line": None},
    ]


def test_parse_vulture_line():
    row = parse_vulture_line("pkg/mod.py:42: unused method 'helper' (60% confidence)")
    assert row == {"kind": "unused-method", "file": "pkg/mod.py", "line": 42, "name": "helper"}
    assert parse_vulture_line("garbage line") is None
    assert parse_vulture_line("") is None


def test_ingest_filter():
    good = {"kind": "unused-method", "file": "pkg/mod.py", "name": "x"}
    assert _ingest_filter(good)
    assert not _ingest_filter({"kind": "unused-method", "file": "", "name": "x"})
    assert not _ingest_filter({"kind": "unused-method", "file": "<synthetic>", "name": "x"})
    assert not _ingest_filter({"kind": "unused-import", "file": "tests/test_x.py", "name": "x"})
    assert _ingest_filter({"kind": "unused-method", "file": "tests/test_x.py", "name": "x"})


def test_cross_check_three_sides():
    candidates = [
        ("f1", "m.agreed", "agreed", "src/m.py", 1, 3, "Function"),
        ("f2", "m.missed", "missed", "src/m.py", 5, 7, "Function"),
    ]
    tool_rows = [
        {"kind": "unused-method", "file": "src/m.py", "line": 2, "name": "agreed"},
        {"kind": "unused-method", "file": "src/m.py", "line": 20, "name": "toolonly"},
    ]
    ledger = cross_check(candidates, tool_rows, "knip")
    assert len(ledger) == 3
    agreed = [r for r in ledger if r[3] == json.dumps({"tool": "knip", "agreed": True})]
    assert len(agreed) == 1
    assert agreed[0][0] == ledger_category("knip")
    assert agreed[0][1] == "knip:agreed@src/m.py"
    assert agreed[0][2] == "deadcode:m.agreed"
    tool_only = [r for r in ledger if r[2] is None]
    assert len(tool_only) == 1
    assert tool_only[0][1] == "knip:toolonly@src/m.py"
    cand_only = [r for r in ledger if r[1] == "deadcode:m.missed"]
    assert len(cand_only) == 1
    assert cand_only[0][2] == "knip:none"


def test_scan_skips_when_no_tools(facts_db, tmp_path, monkeypatch):
    monkeypatch.setattr("vrp.s2_p4.find_knip", lambda: None)
    monkeypatch.setattr("vrp.s2_p4.find_vulture", lambda: None)
    stats = scan(facts_db, tmp_path)
    assert stats == {"knip": "skipped", "vulture": "skipped", "ledger_rows": 0}


def test_scan_knip_failure_reports_failed(facts_db, tmp_path, monkeypatch):
    """R-E E1：knip bin+package.json 在但运行失败——"failed" 不伪装 "skipped"。"""
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr("vrp.s2_p4.find_knip", lambda: "fake-knip")
    monkeypatch.setattr("vrp.s2_p4.find_vulture", lambda: None)
    monkeypatch.setattr("vrp.s2_p4.run_knip", lambda bin_path, repo: None)
    stats = scan(facts_db, tmp_path)
    assert stats["knip"] == "failed"


def test_scan_vulture_no_py_stays_skipped(facts_db, tmp_path, monkeypatch):
    """R-E E1：vulture bin 在但仓无 .py——"skipped"（不适用非失败）。"""
    monkeypatch.setattr("vrp.s2_p4.find_knip", lambda: None)
    monkeypatch.setattr("vrp.s2_p4.find_vulture", lambda: "fake-vulture")
    monkeypatch.setattr("vrp.s2_p4.run_vulture", lambda bin_path, repo: None)
    stats = scan(facts_db, tmp_path)
    assert stats["vulture"] == "skipped"


def test_scan_vulture_failure_reports_failed(facts_db, tmp_path, monkeypatch):
    """R-E E1：vulture bin+py 文件在但运行失败——"failed"。"""
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr("vrp.s2_p4.find_knip", lambda: None)
    monkeypatch.setattr("vrp.s2_p4.find_vulture", lambda: "fake-vulture")
    monkeypatch.setattr("vrp.s2_p4.run_vulture", lambda bin_path, repo: None)
    stats = scan(facts_db, tmp_path)
    assert stats["vulture"] == "failed"


def test_has_py_detection(tmp_path):
    """R-E：_has_py 三层深度检测——恒真 bug（any-of-generators）修复锁定。"""
    from vrp.s2_p4 import _has_py

    assert not _has_py(tmp_path), "empty repo must report no python"
    (tmp_path / "deep" / "deeper").mkdir(parents=True)
    (tmp_path / "deep" / "deeper" / "x.py").write_text("x = 1\n", encoding="utf-8")
    assert _has_py(tmp_path), "depth-2-dir python file must be detected (glob '*/*/*.py')"
    other = tmp_path / "other"
    other.mkdir()
    (other / "a" / "b" / "c").mkdir(parents=True)
    (other / "a" / "b" / "c" / "y.py").write_text("y = 1\n", encoding="utf-8")
    assert not _has_py(other), "depth-3-dir python file is out of probe depth (documented limit)"


def test_run_knip_corrupt_json_returns_none(tmp_path, monkeypatch):
    """R-E E2：knip stdout 损坏 JSON——None（失败信号）不裸崩（R-AL 接缝移至 procs.run_tree）。"""
    rr = {"returncode": 0, "timed_out": False, "stdout": "{broken json", "stderr": ""}
    monkeypatch.setattr(s2_p4.procs, "run_tree", lambda *args, **kwargs: dict(rr))
    assert run_knip("fake-bin", tmp_path) is None


def test_scan_vulture_writes_findings_and_ledger(facts_db, tmp_path, monkeypatch):
    rows = [
        {"kind": "unused-method", "file": "src/m.py", "line": 2, "name": "agreed"},
        {"kind": "unused-method", "file": "src/m.py", "line": 20, "name": "toolonly"},
    ]
    monkeypatch.setattr("vrp.s2_p4.find_knip", lambda: None)
    monkeypatch.setattr("vrp.s2_p4.find_vulture", lambda: "fake-vulture")
    monkeypatch.setattr("vrp.s2_p4.run_vulture", lambda bin_path, repo: rows)
    facts_db.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f1','proj','m.agreed','Function','agreed','src/m.py',1,3,'h')"
    )
    stats = scan(facts_db, tmp_path)
    assert stats["vulture"] == 2
    found = facts_db.execute(
        "SELECT kind, source, anchor_fid, file_path, start_line FROM findings WHERE source='s2-vulture'"
        " ORDER BY start_line"
    ).fetchall()
    assert found == [
        ("unused-method", "s2-vulture", "f1", "src/m.py", 2),
        ("unused-method", "s2-vulture", None, "src/m.py", 20),
    ]
    ledger_count = facts_db.execute(
        "SELECT COUNT(*) FROM discrepancy_ledger WHERE category = ?", (ledger_category("vulture"),)
    ).fetchone()[0]
    assert ledger_count == 2
def test_run_knip_nondict_report_returns_none(tmp_path, monkeypatch):
    """R-AD：knip 输出合法 JSON 非 dict → 与不可解析同 best-effort 降级 None。"""
    rr = {"returncode": 0, "timed_out": False, "stdout": "[1, 2]", "stderr": ""}
    monkeypatch.setattr(s2_p4.procs, "run_tree", lambda *args, **kwargs: dict(rr))
    assert run_knip("knip", tmp_path) is None


def _fake_slow_tool(tmp_path, body_name):
    """跨平台慢工具垫片（R-AI 范式）：win32 .cmd（cmd.exe 直子→python 孙，#84 形态）/ POSIX .sh。"""
    slow = tmp_path / body_name
    slow.write_text("import time\ntime.sleep(90)\nprint('{}')\n", encoding="utf-8")
    if sys.platform == "win32":
        exe = tmp_path / (body_name + ".cmd")
        exe.write_text(f'@"{sys.executable}" "{slow}" %*\n', encoding="utf-8")
    else:
        exe = tmp_path / (body_name + ".sh")
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{slow}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)
    return exe


def test_run_knip_timeout_tree_killed_returns_none(tmp_path, monkeypatch):
    """R-AL：knip 超时（Windows .cmd 垫片→孙进程持管道，#84）——树杀归 None
    （scan 层 "failed" 诚实上报），TimeoutExpired 不逃逸（`vrp s2` 不裸崩中步）。"""
    exe = _fake_slow_tool(tmp_path, "slow_knip.py")
    orig_tree = s2_p4.procs.run_tree
    monkeypatch.setattr(
        s2_p4.procs,
        "run_tree",
        lambda cmd, cwd=None, timeout=None: orig_tree(cmd, cwd=cwd, timeout=2),
    )
    start = time.monotonic()
    assert run_knip(str(exe), tmp_path) is None
    assert time.monotonic() - start < 50, "tree-kill must return within kill-path budget 2+30+15s (#232); orphan-held pipe would hang to sleep(90)"


def test_run_vulture_timeout_tree_killed_returns_none(tmp_path, monkeypatch):
    """R-AL：vulture 超时同 run_knip——树杀归 None，无 TimeoutExpired 逃逸。"""
    (tmp_path / "mod.py").write_text("x = 1\n", encoding="utf-8")  # _has_py gate
    exe = _fake_slow_tool(tmp_path, "slow_vulture.py")
    orig_tree = s2_p4.procs.run_tree
    monkeypatch.setattr(
        s2_p4.procs,
        "run_tree",
        lambda cmd, cwd=None, timeout=None: orig_tree(cmd, cwd=cwd, timeout=2),
    )
    start = time.monotonic()
    assert run_vulture(str(exe), tmp_path) is None
    assert time.monotonic() - start < 50, "tree-kill must return within kill-path budget 2+30+15s (#232); orphan-held pipe would hang to sleep(90)"


def test_scan_vulture_gitignored_rows_dropped(facts_db, tmp_path, monkeypatch):
    """git 仓：vulture 输出中 gitignored 文件的行 ingest 前丢弃——
    vulture_ignored 审计可见（自仓 dogfood：verify/ 语料曾贡献 1272 行）。"""
    from tests.git_helpers import _git, _init_repo

    repo = _init_repo(tmp_path)
    (repo / ".gitignore").write_text("corpus/**\n", encoding="utf-8")
    (repo / "app.py").write_text("def dead():\n    pass\n", encoding="utf-8")
    (repo / "corpus").mkdir()
    (repo / "corpus" / "leak.py").write_text("def gone():\n    pass\n", encoding="utf-8")
    _git(repo, "add", "-A")

    rows = [
        {"kind": "unused-function", "file": "app.py", "line": 1, "name": "dead"},
        {"kind": "unused-function", "file": "corpus/leak.py", "line": 1, "name": "gone"},
    ]
    monkeypatch.setattr("vrp.s2_p4.find_knip", lambda: None)
    monkeypatch.setattr("vrp.s2_p4.find_vulture", lambda: "fake-vulture")
    monkeypatch.setattr("vrp.s2_p4.run_vulture", lambda bin_path, repo: rows)

    stats = s2_p4.scan(facts_db, repo)
    assert stats["vulture"] == 1
    assert stats["vulture_ignored"] == 1
    kept = facts_db.execute(
        "SELECT file_path FROM findings WHERE source = 's2-vulture'"
    ).fetchall()
    assert [r[0] for r in kept] == ["app.py"]


def test_find_knip_env_override(tmp_path, monkeypatch):
    """#364：env 优先级契约——VRP_KNIP_BIN 指向实文件时压倒 work shim/which。"""
    fake = tmp_path / "knip.cmd"
    fake.write_text("", encoding="utf-8")
    monkeypatch.setenv("VRP_KNIP_BIN", str(fake))
    assert find_knip() == str(fake)


def test_find_vulture_which_fallback(monkeypatch):
    """#364：find_vulture 仅 which 单级——找到返路径/找不到返 None 双态。"""
    monkeypatch.setattr("shutil.which", lambda name: "global-vulture")
    assert find_vulture() == "global-vulture"
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert find_vulture() is None

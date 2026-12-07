"""EE3（#253，构想v14）：s2_bandit 外部引擎面——子进程外呼+JSON 归一化。

钉面：find_bandit 三级降级（env→which）、缺失 skipped 降级零写入（p4/jscpd
先例）、罐头 JSON 解析（rc1=有发现正常面/payload 六键/anchor 回填）、rc 边界
（0 干净/1 有发现/其余 RuntimeError）、形状漂移防御（非 JSON/非 dict/非 list
results）、test 树与 IGNORE_DIRS 排除、显式列表分块、同库重扫幂等（DELETE+
INSERT 确定性）、repo 外文件丢弃、超时 RuntimeError、gitignore 面裁剪（git_scope，dogfood
2026-12-07）。

真机 bandit 零依赖：全部 monkeypatch procs.run_tree 回罐头——测试机装没装
bandit 均绿（census R-F3 同款外部工具 mock 纪律）。
"""

import json
import sqlite3
from pathlib import Path

import pytest

from vrp.s2_bandit import FINDINGS_SOURCE, SKIPPED_REASON, scan


def _write(repo: Path, rel: str, text: str = "x = 1\n") -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _rows(con):
    return con.execute(
        "SELECT pathology, kind, source, anchor_fid, file_path, start_line, end_line, payload_json"
        " FROM findings WHERE source = ? ORDER BY file_path, start_line, payload_json",
        (FINDINGS_SOURCE,),
    ).fetchall()


def _canned(run_result, calls=None):
    """fake procs.run_tree：记录调用、回罐头 dict（探针实证形状）。"""

    def _fake(cmd, cwd=None, timeout=None):
        if calls is not None:
            calls.append(list(cmd))
        return dict(run_result)

    return _fake


def _ok_run(repo: Path, results, errors=None, rc=1):
    """罐头成功产物：results 条目 filename 自动落到 repo 下绝对路径。"""
    payload = {
        "errors": errors or [],
        "generated_at": "2026-11-29T00:00:00Z",
        "metrics": {},
        "results": [
            dict(r, filename=str(repo / r["filename"])) for r in results
        ],
    }
    return {
        "returncode": rc,
        "timed_out": False,
        "stdout": json.dumps(payload),
        "stderr": "",
    }


# ---------- find_bandit 三级降级 ----------


def test_find_bandit_env_override_wins(tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    fake_bin = tmp_path / "bandit.exe"
    fake_bin.write_text("", encoding="utf-8")
    monkeypatch.setenv("VRP_BANDIT_BIN", str(fake_bin))
    monkeypatch.setattr(mod.shutil, "which", lambda _n: None)
    assert mod.find_bandit() == str(fake_bin)


def test_find_bandit_env_nonexistent_falls_through(tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    monkeypatch.setenv("VRP_BANDIT_BIN", str(tmp_path / "nope.exe"))
    monkeypatch.setattr(mod.shutil, "which", lambda _n: "C:/found/bandit.exe")
    assert mod.find_bandit() == "C:/found/bandit.exe"


def test_find_bandit_missing_returns_none(monkeypatch):
    import vrp.s2_bandit as mod

    monkeypatch.delenv("VRP_BANDIT_BIN", raising=False)
    monkeypatch.setattr(mod.shutil, "which", lambda _n: None)
    assert mod.find_bandit() is None


# ---------- 缺失降级（p4/jscpd 先例） ----------


def test_scan_missing_bin_skips_zero_writes(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/app.py", "eval('x')\n")
    monkeypatch.setattr(mod, "find_bandit", lambda: None)

    result = scan(facts_db, tmp_path)
    assert result == {"skipped": SKIPPED_REASON}
    assert _rows(facts_db) == []


# ---------- 罐头 JSON 解析与 payload ----------


def test_scan_parses_results_and_payload(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/app.py")
    facts_db.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('fid-f','src.app.f','f','Function','f','src/app.py',1,3,'h')"
    )
    facts_db.commit()

    canned = _ok_run(
        tmp_path,
        [
            {
                "filename": "src/app.py",
                "line_number": 2,
                "col_offset": 4,
                "test_id": "B602",
                "test_name": "subprocess_popen_with_shell_equals_true",
                "issue_severity": "LOW",
                "issue_confidence": "HIGH",
                "issue_text": "subprocess call with shell=True",
                "code": "line",
            }
        ],
    )
    monkeypatch.setattr(mod.procs, "run_tree", _canned(canned))

    result = scan(facts_db, tmp_path)
    assert result["total"] == 1
    assert result["anchored"] == 1
    assert result["per_rule"] == {"B602": 1}
    assert result["files_scanned"] == 1
    assert result["skipped_test"] == 0
    assert result["errors"] == 0

    rows = _rows(facts_db)
    assert len(rows) == 1
    row = rows[0]
    assert row[0] == "P5"
    assert row[1] == "security-candidate"
    assert row[2] == FINDINGS_SOURCE
    assert row[3] == "fid-f"
    assert row[4] == "src/app.py"
    assert (row[5], row[6]) == (2, 2)
    payload = json.loads(row[7])
    assert payload == {
        "rule_id": "B602",
        "severity": "low",
        "language": "py",
        "evidence": "subprocess call with shell=True",
        "confidence": "high",
        "test_name": "subprocess_popen_with_shell_equals_true",
    }


def test_scan_anchor_missing_when_no_symbols(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/orphan.py")
    canned = _ok_run(
        tmp_path,
        [
            {
                "filename": "src/orphan.py",
                "line_number": 1,
                "col_offset": 0,
                "test_id": "B101",
                "test_name": "assert_used",
                "issue_severity": "LOW",
                "issue_confidence": "HIGH",
                "issue_text": "Use of assert",
                "code": "",
            }
        ],
    )
    monkeypatch.setattr(mod.procs, "run_tree", _canned(canned))
    result = scan(facts_db, tmp_path)
    assert result["anchored"] == 0
    assert _rows(facts_db)[0][3] is None


def test_scan_rc_zero_clean_is_normal(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/clean.py")
    monkeypatch.setattr(
        mod.procs, "run_tree", _canned(_ok_run(tmp_path, [], rc=0))
    )
    result = scan(facts_db, tmp_path)
    assert result["total"] == 0
    assert result["per_rule"] == {}
    assert _rows(facts_db) == []


def test_scan_counts_errors_array(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/app.py")
    canned = _ok_run(
        tmp_path,
        [],
        errors=[{"filename": "x", "reason": "No such file or directory"}],
        rc=0,
    )
    monkeypatch.setattr(mod.procs, "run_tree", _canned(canned))
    result = scan(facts_db, tmp_path)
    assert result["errors"] == 1
    assert result["total"] == 0


# ---------- rc 边界与形状漂移防御 ----------


def test_scan_rc_two_raises(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/app.py")
    bad = {"returncode": 2, "timed_out": False, "stdout": "", "stderr": "boom"}
    monkeypatch.setattr(mod.procs, "run_tree", _canned(bad))
    with pytest.raises(RuntimeError, match="bandit failed \\(rc=2\\)"):
        scan(facts_db, tmp_path)


def test_scan_timeout_raises(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/app.py")
    timed = {"returncode": 0, "timed_out": True, "stdout": "", "stderr": ""}
    monkeypatch.setattr(mod.procs, "run_tree", _canned(timed))
    with pytest.raises(RuntimeError, match="timed out"):
        scan(facts_db, tmp_path)


def test_scan_non_json_raises(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/app.py")
    junk = {"returncode": 0, "timed_out": False, "stdout": "not json", "stderr": ""}
    monkeypatch.setattr(mod.procs, "run_tree", _canned(junk))
    with pytest.raises(RuntimeError, match="non-JSON"):
        scan(facts_db, tmp_path)


def test_scan_non_dict_json_raises(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/app.py")
    junk = {"returncode": 0, "timed_out": False, "stdout": "[]", "stderr": ""}
    monkeypatch.setattr(mod.procs, "run_tree", _canned(junk))
    with pytest.raises(RuntimeError, match="non-dict JSON"):
        scan(facts_db, tmp_path)


def test_scan_non_list_results_raises(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/app.py")
    junk = {
        "returncode": 1,
        "timed_out": False,
        "stdout": json.dumps({"results": {"bad": "shape"}}),
        "stderr": "",
    }
    monkeypatch.setattr(mod.procs, "run_tree", _canned(junk))
    with pytest.raises(RuntimeError, match="non-list results"):
        scan(facts_db, tmp_path)


# ---------- 排除、分块、幂等、repo 外防御 ----------


def test_scan_excludes_test_and_ignored_trees(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/prod.py")
    _write(tmp_path, "tests/test_leak.py")
    _write(tmp_path, "node_modules/mod.py")
    _write(tmp_path, "src/test_gen.py")
    calls: list = []
    # git_scope 走真实 procs.run_tree——罐头 mock 只会 bandit 面，git 面
    # 一并钉 None（tmp fixture 非 git 仓，生产同回退）
    monkeypatch.setattr("vrp.git_scope.not_ignored_files", lambda repo: None)
    monkeypatch.setattr(mod.procs, "run_tree", _canned(_ok_run(tmp_path, []), calls))

    result = scan(facts_db, tmp_path)
    assert len(calls) == 1
    targets = calls[0][4:]  # [bin, -f, json, -q, *files]
    assert targets == [str(tmp_path / "src" / "prod.py")]
    assert result["skipped_test"] == 2  # tests/ 目录 + test_ 前缀
    assert result["files_scanned"] == 1


def test_scan_chunks_explicit_file_list(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    for i in range(5):
        _write(tmp_path, f"src/m{i}.py")
    monkeypatch.setattr(mod, "CHUNK", 2)
    calls: list = []
    monkeypatch.setattr("vrp.git_scope.not_ignored_files", lambda repo: None)
    monkeypatch.setattr(mod.procs, "run_tree", _canned(_ok_run(tmp_path, []), calls))

    result = scan(facts_db, tmp_path)
    assert len(calls) == 3  # 2+2+1
    assert result["files_scanned"] == 5
    passed = [Path(p) for cmd in calls for p in cmd[4:]]
    assert sorted(passed) == sorted(tmp_path / "src" / f"m{i}.py" for i in range(5))


def test_scan_idempotent_rerun_identical(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/app.py")
    hit = {
        "filename": "src/app.py",
        "line_number": 1,
        "col_offset": 0,
        "test_id": "B602",
        "test_name": "subprocess_popen_with_shell_equals_true",
        "issue_severity": "LOW",
        "issue_confidence": "HIGH",
        "issue_text": "subprocess call with shell=True",
        "code": "",
    }
    monkeypatch.setattr(mod.procs, "run_tree", _canned(_ok_run(tmp_path, [hit])))

    first = scan(facts_db, tmp_path)
    rows_first = _rows(facts_db)
    second = scan(facts_db, tmp_path)
    assert second == first
    assert _rows(facts_db) == rows_first


def test_scan_drops_results_outside_repo(facts_db, tmp_path, monkeypatch):
    import vrp.s2_bandit as mod

    _write(tmp_path, "src/app.py")
    payload = {
        "errors": [],
        "generated_at": "t",
        "metrics": {},
        "results": [
            {
                "filename": "D:/elsewhere/outside.py",
                "line_number": 1,
                "col_offset": 0,
                "test_id": "B101",
                "test_name": "assert_used",
                "issue_severity": "LOW",
                "issue_confidence": "HIGH",
                "issue_text": "assert",
                "code": "",
            }
        ],
    }
    junk = {
        "returncode": 1,
        "timed_out": False,
        "stdout": json.dumps(payload),
        "stderr": "",
    }
    monkeypatch.setattr(mod.procs, "run_tree", _canned(junk))
    result = scan(facts_db, tmp_path)
    assert result["total"] == 0
    assert _rows(facts_db) == []


def test_targets_gitignored_files_skipped(tmp_path):
    """git 仓：.gitignored py 不进 bandit 目标面（自仓 dogfood：verify/ 语料
    +work/archive 曾贡献 887 findings 越界）——skipped_ignored 审计可见。"""
    from tests.git_helpers import _git, _init_repo
    from vrp.s2_bandit import _targets

    repo = _init_repo(tmp_path)
    _write(repo, ".gitignore", "corpus/**\n")
    _write(repo, "app.py")
    _write(repo, "corpus/leak.py")
    _git(repo, "add", "-A")

    chunks, skipped_test, skipped_exclude, skipped_ignored = _targets(repo)
    assert skipped_ignored == 1
    assert [p.relative_to(repo).as_posix() for c in chunks for p in c] == ["app.py"]

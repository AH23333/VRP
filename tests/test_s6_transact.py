import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from vrp import s6_transact

SCHEMA = Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql"


def _mk_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("def old():\n    return 1\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".vrp/\n", encoding="utf-8")
    for args in (
        ["git", "init", "-q"],
        ["git", "add", "-A"],
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "init"],
    ):
        subprocess.run(args, cwd=repo, check=True, capture_output=True)
    return repo


def _mk_facts(repo: Path, symbols, edges=()) -> Path:
    db = repo / ".vrp" / "facts.db"
    db.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(db)
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    for fid, qn, name, path in symbols:
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, content_hash)"
            " VALUES (?,?,?,?,?,?,?)",
            (fid, "p", qn, "Function", name, path, "h-" + fid),
        )
    for src, dst in edges:
        con.execute(
            "INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES (?,?,'CALLS','E2')",
            (src, dst),
        )
    con.commit()
    con.close()
    return db


def _write_tx(tmp_path: Path, tx: dict) -> Path:
    path = tmp_path / "tx.json"
    path.write_text(json.dumps(tx, ensure_ascii=False), encoding="utf-8")
    return path


def _patch_pipeline(monkeypatch, post_symbols, facts_symbols_after=None, post_edges=()):
    calls = {"index": 0, "etl": []}

    def fake_index(repo, name, reindex=False, timeout=3600):
        calls["index"] += 1
        return {"status": "indexed"}

    def fake_etl(repo, cbm_name, out_db=None):
        out = Path(out_db)
        calls["etl"].append(out.name)
        con = sqlite3.connect(out)
        if out.name.startswith("facts.db.post-"):
            con.executescript(SCHEMA.read_text(encoding="utf-8"))
        else:
            con.execute("DELETE FROM symbols")
        for fid, qn in post_symbols if out.name.startswith("facts.db.post-") else (facts_symbols_after or post_symbols):
            con.execute(
                "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, content_hash)"
                " VALUES (?,?,?,?,?,?,?)",
                (fid, "p", qn, "Function", qn.split(".")[-1], "a.py", "h-" + fid),
            )
        if out.name.startswith("facts.db.post-"):
            for src, dst in post_edges:
                con.execute(
                    "INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES (?,?,'CALLS','E2')",
                    (src, dst),
                )
        con.commit()
        con.close()
        return {}

    def fake_call_code_atlas(repo, tool, arguments, timeout=120):
        return {"status": "skipped", "reason": "mocked in tests"}

    monkeypatch.setattr(s6_transact.s1_cbm, "index_repository", fake_index)
    monkeypatch.setattr(s6_transact.etl, "run_etl", fake_etl)
    monkeypatch.setattr(s6_transact.s0_precheck, "discover_commands", lambda repo: {})
    monkeypatch.setattr(s6_transact, "call_code_atlas", fake_call_code_atlas)
    monkeypatch.setattr(
        s6_transact.s6_difftastic,
        "check_edits",
        lambda repo, tx, pre_db, post_db, timeout=60: {
            "status": "ok",
            "files": {},
            "checked": 0,
            "unaccounted": [],
        },
    )
    return calls


def test_load_transaction_valid(tmp_path):
    path = _write_tx(
        tmp_path,
        {
            "id": "tx-0001",
            "type": "T2",
            "summary": "cleanup",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "pkg/a.py", "op": "modify", "content": "x = 1\n"}],
        },
    )
    tx = s6_transact.load_transaction(path)
    assert tx["type"] == "T2"
    assert tx["edits"][0]["file"] == Path("pkg/a.py")
    assert tx["declared_moves"][0]["from"] == "p.a.old"


@pytest.mark.parametrize(
    "tx",
    [
        {"id": "", "type": "T1", "edits": [{"file": "a", "op": "delete"}]},
        {"id": "t", "type": "T9", "edits": [{"file": "a", "op": "delete"}]},
        {"id": "t", "type": "T1", "edits": []},
        {"id": "t", "type": "T1", "edits": [{"file": "C:/abs.py", "op": "delete"}]},
        {"id": "t", "type": "T1", "edits": [{"file": "/posix-abs.py", "op": "delete"}]},
        {"id": "t", "type": "T1", "edits": [{"file": "../up.py", "op": "delete"}]},
        {"id": "t", "type": "T1", "edits": [{"file": "a.py", "op": "create"}]},
        {"id": "t", "type": "T1", "edits": [{"file": "a.py", "op": "destroy", "content": "x"}]},
        {"id": "t", "type": "T1", "edits": [{"file": "a.py", "op": "delete"}], "declared_moves": ["bad"]},
    ],
)
def test_load_transaction_rejects(tmp_path, tx):
    path = _write_tx(tmp_path, tx)
    with pytest.raises(ValueError):
        s6_transact.load_transaction(path)


def test_apply_and_rollback_edits(tmp_path):
    repo = _mk_repo(tmp_path)
    before = (repo / "a.py").read_text(encoding="utf-8")
    edits = [
        {"file": Path("a.py"), "op": "modify", "content": "changed = True\n"},
        {"file": Path("new_dir/b.py"), "op": "create", "content": "x = 1\n"},
    ]
    s6_transact.apply_edits(repo, edits)
    assert (repo / "a.py").read_text(encoding="utf-8") != before
    assert (repo / "new_dir/b.py").is_file()
    s6_transact.rollback_edits(repo, edits)
    assert (repo / "a.py").read_text(encoding="utf-8") == before
    assert not (repo / "new_dir/b.py").exists()
    assert s6_transact.git_clean(repo)


def test_transact_t1_committed(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    calls = _patch_pipeline(monkeypatch, [("f2", "p.a.new")])
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-1",
            "type": "T1",
            "summary": "rename old to new",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "committed"
    assert verdict["failed_gate"] is None
    assert verdict["confidence"] == "degraded"
    assert [g["gate"] for g in verdict["gates"]] == ["G1", "G2", "G3", "G4"]
    assert calls["index"] == 1
    assert "facts.db.post-tx-1" in calls["etl"]
    assert s6_transact.git_clean(repo)
    head = s6_transact.git_head(repo)
    assert head
    log = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=repo, capture_output=True, text=True)
    assert log.stdout.strip() == "vrp tx-1: rename old to new [T1]"
    verdict_file = repo / ".vrp" / "verdicts" / "tx-1.json"
    assert json.loads(verdict_file.read_text(encoding="utf-8"))["status"] == "committed"
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-1'").fetchone()[0] == "committed"
    assert con.execute("SELECT COUNT(*) FROM gate_results").fetchone()[0] == 4
    assert con.execute("SELECT qualified_name FROM symbols").fetchall() == [("p.a.new",)]
    con.close()


def test_transact_t1_undeclared_rolled_back(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    before = (repo / "a.py").read_text(encoding="utf-8")
    _patch_pipeline(monkeypatch, [("f2", "p.a.new"), ("f3", "p.a.sneaky")])
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-2",
            "type": "T1",
            "summary": "rename with extra",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "rolled_back"
    assert verdict["failed_gate"] == "G4"
    assert (repo / "a.py").read_text(encoding="utf-8") == before
    assert s6_transact.git_clean(repo)
    assert not (repo / ".vrp" / "facts.db.post-tx-2").exists()
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-2'").fetchone()[0] == "rolled_back"
    assert con.execute("SELECT qualified_name FROM symbols").fetchall() == [("p.a.old",)]
    con.close()


def test_transact_t2_dangling_rolled_back(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(
        repo,
        [("f1", "p.a.helper", "helper", "a.py"), ("f2", "p.a.user", "user", "a.py")],
        edges=[("f2", "f1")],
    )
    _patch_pipeline(monkeypatch, [("f2", "p.a.user")])
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-3",
            "type": "T2",
            "summary": "remove used helper",
            "edits": [{"file": "a.py", "op": "modify", "content": "def user():\n    return 2\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "rolled_back"
    assert verdict["failed_gate"] == "G4"
    g4 = next(g for g in verdict["gates"] if g["gate"] == "G4")
    assert g4["detail"]["reason"] == "dangling-reference"
    assert g4["detail"]["code"] == "gate/G4/dangling-reference"
    assert s6_transact.git_clean(repo)


def test_transact_t2_dead_removal_committed(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(
        repo,
        [("f1", "p.a.helper", "helper", "a.py"), ("f2", "p.a.user", "user", "a.py")],
        edges=[("f1", "f2")],
    )
    _patch_pipeline(monkeypatch, [("f2", "p.a.user")])
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-4",
            "type": "T2",
            "summary": "remove dead helper",
            "edits": [{"file": "a.py", "op": "modify", "content": "def user():\n    return 2\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "committed"
    g5 = next(g for g in verdict["gates"] if g["gate"] == "G5")
    assert g5["status"] == "pass"
    assert g5["detail"]["post"] <= g5["detail"]["pre"]


def test_transact_t2_deadcode_increase_rolled_back(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.user", "user", "a.py")])
    _patch_pipeline(monkeypatch, [("f1", "p.a.user"), ("f3", "p.a.orphan")])
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-5",
            "type": "T2",
            "summary": "adds dead code",
            "edits": [{"file": "a.py", "op": "modify", "content": "def user():\n    return 1\n\ndef orphan():\n    return 2\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "rolled_back"
    assert verdict["failed_gate"] == "G5"
    assert s6_transact.git_clean(repo)


def test_transact_t4_needs_confirmation(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    _patch_pipeline(monkeypatch, [("f2", "p.a.new")])
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-6",
            "type": "T4",
            "summary": "change behavior",
            "edits": [{"file": "a.py", "op": "modify", "content": "def old():\n    return 2\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "needs_confirmation"
    assert (repo / "a.py").read_text(encoding="utf-8") == "def old():\n    return 1\n"
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-6'").fetchone()[0] == "needs_confirmation"
    con.close()


def test_transact_rescan_crash_aborts_and_rolls_back(tmp_path, monkeypatch):
    """H1: an exception after apply_edits (G1 rescan) must not leave a dirty
    tree, a 'running' transaction row, or a missing verdict file."""
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    before = (repo / "a.py").read_text(encoding="utf-8")
    _patch_pipeline(monkeypatch, [("f2", "p.a.new")])
    state = {}

    def crash_index(repo_, name, reindex=False, timeout=3600):
        state["dirty_after_apply"] = (repo_ / "a.py").read_text(encoding="utf-8") != before
        raise RuntimeError("rescan exploded")

    monkeypatch.setattr(s6_transact.s1_cbm, "index_repository", crash_index)
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-crash",
            "type": "T1",
            "summary": "rename then crash",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert state["dirty_after_apply"], "crash must happen after edits were applied"
    assert verdict["status"] == "aborted"
    assert verdict["failed_gate"] == "G1"
    assert (repo / "a.py").read_text(encoding="utf-8") == before
    assert s6_transact.git_clean(repo)
    assert not (repo / ".vrp" / "facts.db.post-tx-crash").exists()
    verdict_file = repo / ".vrp" / "verdicts" / "tx-crash.json"
    assert json.loads(verdict_file.read_text(encoding="utf-8"))["status"] == "aborted"
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-crash'").fetchone()[0] == "aborted"
    con.close()


def test_transact_gate_window_ki_aborts_and_rolls_back(tmp_path, monkeypatch):
    """R-P：gates 窗口 Ctrl-C（KeyboardInterrupt 非 Exception 子类）同样走
    H1 恢复边界——rollback + aborted verdict + DB 记账后原样重抛（保
    Ctrl-C 退出语义）；不得裸逃留脏树/"running" 残行/无 verdict。"""
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    before = (repo / "a.py").read_text(encoding="utf-8")
    _patch_pipeline(monkeypatch, [("f2", "p.a.new")])

    def ki_index(repo_, name, reindex=False, timeout=3600):
        raise KeyboardInterrupt()

    monkeypatch.setattr(s6_transact.s1_cbm, "index_repository", ki_index)
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-ki",
            "type": "T1",
            "summary": "ki in gate window",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    with pytest.raises(KeyboardInterrupt):
        s6_transact.transact(repo, tx, "proj")
    assert (repo / "a.py").read_text(encoding="utf-8") == before  # 树回滚
    assert s6_transact.git_clean(repo)
    assert not (repo / ".vrp" / "facts.db.post-tx-ki").exists()
    verdict = json.loads((repo / ".vrp" / "verdicts" / "tx-ki.json").read_text(encoding="utf-8"))
    assert verdict["status"] == "aborted"
    assert verdict["failed_gate"] == "G1"
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-ki'").fetchone()[0] == "aborted"
    con.close()


def test_transact_apply_ki_rolled_back_and_reraised(tmp_path, monkeypatch):
    """R-P：apply_edits 窗口 Ctrl-C 同样走恢复边界（修前窄捕
    RuntimeError/OSError 让 KI 绕过 rollback 裸逃）——rolled_back verdict
    + DB 记账后重抛，不得留 "running" 残行/无 verdict。"""
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    before = (repo / "a.py").read_text(encoding="utf-8")

    def ki_apply(repo_, edits):
        raise KeyboardInterrupt()

    monkeypatch.setattr(s6_transact, "apply_edits", ki_apply)
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-ki-apply",
            "type": "T1",
            "summary": "ki at apply",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    with pytest.raises(KeyboardInterrupt):
        s6_transact.transact(repo, tx, "proj")
    assert (repo / "a.py").read_text(encoding="utf-8") == before  # 树未被改动
    verdict = json.loads((repo / ".vrp" / "verdicts" / "tx-ki-apply.json").read_text(encoding="utf-8"))
    assert verdict["status"] == "rolled_back"
    assert verdict["failed_gate"] == "G0"
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-ki-apply'").fetchone()[0] == "rolled_back"
    con.close()


def test_git_timeout_raises_runtime_error(tmp_path, monkeypatch):
    """R-AP：_git 超时收编 procs.run_tree（树杀）——timed_out 响亮
    RuntimeError，事务不做半步（修前裸 TimeoutExpired 穿 mcp _guard 炸 server）。"""
    repo = _mk_repo(tmp_path)

    def fake_tree(cmd, cwd=None, timeout=None, env=None):
        return {"returncode": -1, "timed_out": True, "stdout": "", "stderr": ""}

    monkeypatch.setattr(s6_transact.procs, "run_tree", fake_tree)
    with pytest.raises(RuntimeError, match="timed out"):
        s6_transact.git_clean(repo)


def test_transact_dirty_tree_refused_by_cli(tmp_path):
    repo = _mk_repo(tmp_path)
    (repo / "a.py").write_text("dirty = True\n", encoding="utf-8")
    assert not s6_transact.git_clean(repo)


def test_transact_t1_edge_mismatch_rolled_back(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(
        repo,
        [("f1", "p.a.old", "old", "a.py"), ("f2", "p.a.caller", "caller", "b.py")],
        edges=[("f2", "f1")],
    )
    _patch_pipeline(monkeypatch, [("f2", "p.a.caller"), ("f3", "p.a.new")], post_edges=[])
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-edge",
            "type": "T1",
            "summary": "rename forgot caller",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "rolled_back"
    assert verdict["failed_gate"] == "G4"
    g4 = next(g for g in verdict["gates"] if g["gate"] == "G4")
    assert g4["detail"]["reason"] == "edge-mismatch"
    assert g4["detail"]["code"] == "gate/G4/edge-mismatch"
    assert g4["detail"]["missing"] == ["p.a.caller -CALLS-> p.a.new"]
    assert s6_transact.git_clean(repo)


def test_transact_t1_edge_carried_committed(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(
        repo,
        [("f1", "p.a.old", "old", "a.py"), ("f2", "p.a.caller", "caller", "b.py")],
        edges=[("f2", "f1")],
    )
    _patch_pipeline(
        monkeypatch,
        [("f2", "p.a.caller"), ("f3", "p.a.new")],
        post_edges=[("f2", "f3")],
    )
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-edge2",
            "type": "T1",
            "summary": "rename with caller updated",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "committed"
    g4 = next(g for g in verdict["gates"] if g["gate"] == "G4")
    assert g4["detail"]["verify_changes"]["status"] == "skipped"


def test_transact_t2_verify_broken_rolled_back(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(
        repo,
        [("f1", "p.a.helper", "helper", "a.py"), ("f2", "p.a.user", "user", "a.py")],
        edges=[("f1", "f2")],
    )
    _patch_pipeline(monkeypatch, [("f2", "p.a.user")])
    monkeypatch.setattr(
        s6_transact,
        "call_code_atlas",
        lambda repo, tool, arguments, timeout=120: {
            "status": "ok",
            "text": (
                "verified 1 changed file(s) against HEAD: 1 broken, 0 to check, 0 informational\n\n"
                "BROKEN a.py: exported function helper was removed and is still referenced — b.py:3 (call)"
            ),
            "chars": 140,
        },
    )
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-vb",
            "type": "T2",
            "summary": "remove helper",
            "edits": [{"file": "a.py", "op": "modify", "content": "def user():\n    return 2\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "rolled_back"
    assert verdict["failed_gate"] == "G4"
    g4 = next(g for g in verdict["gates"] if g["gate"] == "G4")
    assert g4["detail"]["reason"] == "verify-broken"
    assert g4["detail"]["code"] == "gate/G4/verify-broken"
    assert any("helper" in b for b in g4["detail"]["broken"])
    assert s6_transact.git_clean(repo)


def test_transact_t2_verify_ok_committed(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(
        repo,
        [("f1", "p.a.helper", "helper", "a.py"), ("f2", "p.a.user", "user", "a.py")],
        edges=[("f1", "f2")],
    )
    _patch_pipeline(monkeypatch, [("f2", "p.a.user")])
    monkeypatch.setattr(
        s6_transact,
        "call_code_atlas",
        lambda repo, tool, arguments, timeout=120: {
            "status": "ok",
            "text": "verified 1 changed file(s) against HEAD: 0 broken, 0 to check, 1 informational\n\nINFO a.py: exported function helper removed — no remaining references in the index",
            "chars": 130,
        },
    )
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-vo",
            "type": "T2",
            "summary": "remove dead helper",
            "edits": [{"file": "a.py", "op": "modify", "content": "def user():\n    return 2\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "committed"
    g4 = next(g for g in verdict["gates"] if g["gate"] == "G4")
    assert g4["detail"]["verify_changes"] == {"broken": 0, "checks": 0}


def test_transact_t1_structural_change_rolled_back(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    before = (repo / "a.py").read_text(encoding="utf-8")
    _patch_pipeline(monkeypatch, [("f2", "p.a.new")])
    monkeypatch.setattr(
        s6_transact.s6_difftastic,
        "check_edits",
        lambda repo, tx, pre_db, post_db, timeout=60: {
            "status": "fail",
            "files": {"a.py": "unaccounted"},
            "checked": 1,
            "unaccounted": [{"file": "a.py", "blocks": [{"rhs": {"line": 2, "tokens": ["+", "0"]}}]}],
        },
    )
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-sc",
            "type": "T1",
            "summary": "rename with sneaky body change",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1 + 0\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "rolled_back"
    assert verdict["failed_gate"] == "G4"
    g4 = next(g for g in verdict["gates"] if g["gate"] == "G4")
    assert g4["detail"]["reason"] == "structural-change"
    assert g4["detail"]["code"] == "gate/G4/structural-change"
    assert g4["detail"]["checked"] == 1
    assert g4["detail"]["unaccounted"][0]["file"] == "a.py"
    assert (repo / "a.py").read_text(encoding="utf-8") == before
    assert s6_transact.git_clean(repo)


def test_transact_t1_difftastic_not_found_degrades(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    _patch_pipeline(monkeypatch, [("f2", "p.a.new")])
    monkeypatch.setattr(
        s6_transact.s6_difftastic,
        "check_edits",
        lambda repo, tx, pre_db, post_db, timeout=60: {"status": "not-found"},
    )
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-nf",
            "type": "T1",
            "summary": "rename without difftastic installed",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "committed"
    g4 = next(g for g in verdict["gates"] if g["gate"] == "G4")
    assert g4["detail"]["difftastic"] == {"status": "not-found"}


def test_transact_batch_all_committed(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    _patch_pipeline(monkeypatch, [("f2", "p.a.new")])
    tx_dir = tmp_path / "txs"
    tx_dir.mkdir()
    (tx_dir / "01-rename.json").write_text(
        json.dumps(
            {
                "id": "tx-b1",
                "type": "T1",
                "summary": "rename",
                "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
                "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
            }
        ),
        encoding="utf-8",
    )
    (tx_dir / "02-touch.json").write_text(
        json.dumps(
            {
                "id": "tx-b2",
                "type": "T3",
                "summary": "touch",
                "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 2\n"}],
            }
        ),
        encoding="utf-8",
    )
    result = s6_transact.transact_batch(repo, tx_dir, "proj")
    assert result["total"] == 2
    assert result["count"] == 2
    assert result["committed"] == 2
    assert result["statuses"] == ["committed", "committed"]
    assert result["stopped_at"] is None
    assert s6_transact.git_clean(repo)
    log = subprocess.run(["git", "log", "--format=%s"], cwd=repo, capture_output=True, text=True)
    assert "vrp tx-b2: touch [T3]" in log.stdout
    assert "vrp tx-b1: rename [T1]" in log.stdout


def test_transact_batch_stops_on_failure(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    _patch_pipeline(monkeypatch, [("f2", "p.a.new"), ("f3", "p.a.sneaky")])
    tx_dir = tmp_path / "txs"
    tx_dir.mkdir()
    (tx_dir / "01-bad.json").write_text(
        json.dumps(
            {
                "id": "tx-c1",
                "type": "T1",
                "summary": "undeclared extra",
                "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
                "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
            }
        ),
        encoding="utf-8",
    )
    (tx_dir / "02-good.json").write_text(
        json.dumps(
            {
                "id": "tx-c2",
                "type": "T3",
                "summary": "touch",
                "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 2\n"}],
            }
        ),
        encoding="utf-8",
    )
    result = s6_transact.transact_batch(repo, tx_dir, "proj")
    assert result["count"] == 1
    assert result["statuses"] == ["rolled_back"]
    assert result["stopped_at"] == "01-bad.json"
    assert s6_transact.git_clean(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT COUNT(*) FROM transactions WHERE tid = 'tx-c2'").fetchone()[0] == 0
    con.close()


def test_transact_batch_continue_on_fail(tmp_path, monkeypatch):
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    _patch_pipeline(monkeypatch, [("f2", "p.a.new"), ("f3", "p.a.sneaky")])
    tx_dir = tmp_path / "txs"
    tx_dir.mkdir()
    (tx_dir / "01-bad.json").write_text(
        json.dumps(
            {
                "id": "tx-d1",
                "type": "T1",
                "summary": "undeclared extra",
                "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
                "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
            }
        ),
        encoding="utf-8",
    )
    (tx_dir / "02-good.json").write_text(
        json.dumps(
            {
                "id": "tx-d2",
                "type": "T3",
                "summary": "touch",
                "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 2\n"}],
            }
        ),
        encoding="utf-8",
    )
    result = s6_transact.transact_batch(repo, tx_dir, "proj", continue_on_fail=True)
    assert result["count"] == 2
    assert result["statuses"] == ["rolled_back", "committed"]
    assert result["stopped_at"] is None
    assert result["committed"] == 1
    assert s6_transact.git_clean(repo)


def test_transact_refuses_dirty_tree(tmp_path, monkeypatch):
    """脏树前置在 transact 唯一代码路径内强制——MCP tx_run/直调不得把 WIP 卷进 tx 提交。"""
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    _patch_pipeline(monkeypatch, [("f1", "p.a.old")])
    (repo / "a.py").write_text("DIRTY = True\n", encoding="utf-8")
    tx = _write_tx(
        tmp_path,
        {"id": "tx-dirty", "type": "T2", "summary": "dirty", "edits": [{"file": "a.py", "op": "modify", "content": "x = 1\n"}]},
    )
    with pytest.raises(RuntimeError, match="working tree not clean"):
        s6_transact.transact(repo, tx, "proj")
    # 拒绝发生在任何变更/登记之前
    assert (repo / "a.py").read_text(encoding="utf-8") == "DIRTY = True\n"
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    try:
        assert con.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0
    finally:
        con.close()


def test_transact_commit_failure_aborted_not_fake_committed(tmp_path, monkeypatch):
    """commit 先于 committed 记账：提交失败必须回滚+诚实 aborted（G6），不得留下 DB=committed 假象。"""

    def failing_commit(repo_arg, message):
        raise RuntimeError("git commit failed: nothing to commit, working tree clean")

    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    _patch_pipeline(monkeypatch, [("f1", "p.a.old")])
    monkeypatch.setattr(s6_transact, "git_commit_all", failing_commit)
    same = (repo / "a.py").read_text(encoding="utf-8")
    tx = _write_tx(
        tmp_path,
        {"id": "tx-noop", "type": "T3", "summary": "noop", "edits": [{"file": "a.py", "op": "modify", "content": same}]},
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "aborted"
    assert verdict["failed_gate"] == "G6"
    gate = [g for g in verdict["gates"] if g["gate"] == "G6"][0]
    assert gate["status"] == "fail"
    assert gate["detail"]["reason"] == "commit-failed"
    assert gate["detail"]["code"] == "gate/G6/commit-failed"
    assert (repo / ".vrp" / "verdicts" / "tx-noop.json").is_file()
    assert s6_transact.git_clean(repo)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    try:
        assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-noop'").fetchone()[0] == "aborted"
    finally:
        con.close()


def test_rollback_edits_str_file_symmetry(tmp_path):
    """R-N：apply_edits 接受 str file（JSON 直出形态），rollback 同型不能崩。"""
    repo = _mk_repo(tmp_path)
    s6_transact.apply_edits(repo, [{"file": "a.py", "op": "modify", "content": "broken\n"}])
    assert (repo / "a.py").read_text(encoding="utf-8") == "broken\n"
    restored = s6_transact.rollback_edits(repo, [{"file": "a.py", "op": "modify"}])
    assert (repo / "a.py").read_text(encoding="utf-8") == "def old():\n    return 1\n"
    assert "restored a.py" in restored


@pytest.mark.parametrize(
    "fail_step,expect",
    [("add", "git add failed"), ("reset", "git reset failed")],
)
def test_git_commit_all_step_failure_poison_guard(tmp_path, monkeypatch, fail_step, expect):
    """R-N：add/reset 失败必须响亮报错并禁止 commit（旧索引毒内容拦截）。

    add -A 的 rc 原先未查：index.lock 争用下静默放过，commit 提交旧索引
    ——别人 staged 未提交的内容被毒化进事务提交。守卫：失败步响亮报错、
    HEAD 不动、毒内容不入提交。
    """
    repo = _mk_repo(tmp_path)
    (repo / "evil.py").write_text("evil\n", encoding="utf-8")
    subprocess.run(["git", "add", "evil.py"], cwd=repo, check=True, capture_output=True)
    head_before = s6_transact.git_head(repo)

    real_git = s6_transact._git

    def fake_git(repo_arg, *args):
        if args[0] == fail_step:
            # R-AP：_git 返回 dict（procs.run_tree 形状）
            return {"returncode": 1, "timed_out": False, "stdout": "",
                    "stderr": f"fatal: simulated {fail_step} failure"}
        return real_git(repo_arg, *args)

    monkeypatch.setattr(s6_transact, "_git", fake_git)
    with pytest.raises(RuntimeError, match=expect):
        s6_transact.git_commit_all(repo, "m")
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, encoding="utf-8"
    )
    assert proc.stdout.strip() == head_before  # 没有新提交，毒内容未入历史



def test_transact_commit_window_ki_before_commit_aborted(tmp_path, monkeypatch):
    """#303 探针 A：commit 窗口 Ctrl-C（HEAD 未动）——aborted verdict + G6 +
    树回滚 + DB 记账后重抛；不得裸逃留 "running" 残行/无 verdict/脏树。"""
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    before = (repo / "a.py").read_text(encoding="utf-8")
    _patch_pipeline(monkeypatch, [("f2", "p.a.new")])

    def ki_commit(repo, message):
        raise KeyboardInterrupt()

    monkeypatch.setattr(s6_transact, "git_commit_all", ki_commit)
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-ki-commit",
            "type": "T1",
            "summary": "ki at commit",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    with pytest.raises(KeyboardInterrupt):
        s6_transact.transact(repo, tx, "proj")
    assert (repo / "a.py").read_text(encoding="utf-8") == before  # 树回滚
    assert s6_transact.git_clean(repo)
    verdict = json.loads((repo / ".vrp" / "verdicts" / "tx-ki-commit.json").read_text(encoding="utf-8"))
    assert verdict["status"] == "aborted"
    assert verdict["failed_gate"] == "G6"
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-ki-commit'").fetchone()[0] == "aborted"
    con.close()


def test_transact_commit_window_ki_after_commit_committed(tmp_path, monkeypatch):
    """#303：Ctrl-C 打在 git commit 完成后（HEAD 已前移）——commit 是既成事实，
    回滚不可行也不该：committed verdict + interrupted 键 + DB committed。"""
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    _patch_pipeline(monkeypatch, [("f2", "p.a.new")])
    real_commit = s6_transact.git_commit_all

    def commit_then_ki(repo, message):
        real_commit(repo, message)
        raise KeyboardInterrupt()

    monkeypatch.setattr(s6_transact, "git_commit_all", commit_then_ki)
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-ki-after",
            "type": "T1",
            "summary": "ki after commit",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    with pytest.raises(KeyboardInterrupt):
        s6_transact.transact(repo, tx, "proj")
    verdict = json.loads((repo / ".vrp" / "verdicts" / "tx-ki-after.json").read_text(encoding="utf-8"))
    assert verdict["status"] == "committed"
    assert verdict["interrupted"] == "commit-completed-before-interrupt"
    assert verdict["commit"]
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-ki-after'").fetchone()[0] == "committed"
    con.close()


def test_transact_etl_promote_failure_verdict_written(tmp_path, monkeypatch):
    """#303 探针 B：commit 后 etl promote 失败——verdict 必写（docstring
    "Every run writes" 承诺）：committed + etl_refresh_error 诚实上报，
    不得裸穿留 DB=committed 却无 verdict 文件（跨轮不可见）。"""
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    calls = _patch_pipeline(monkeypatch, [("f2", "p.a.new")])
    real_etl = s6_transact.etl.run_etl

    def flaky_etl(repo_, cbm_name, out_db=None):
        # G1 的 post- 库放行；commit 后的 promote（facts.db）第一次即抛
        if Path(out_db).name.startswith("facts.db.post-"):
            return real_etl(repo_, cbm_name, out_db=out_db)
        raise RuntimeError("etl promote boom")

    monkeypatch.setattr(s6_transact.etl, "run_etl", flaky_etl)
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-etl-boom",
            "type": "T1",
            "summary": "promote fails",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "committed"
    assert verdict["etl_refresh_error"] == "etl promote boom"
    file_verdict = json.loads((repo / ".vrp" / "verdicts" / "tx-etl-boom.json").read_text(encoding="utf-8"))
    assert file_verdict["status"] == "committed"
    assert file_verdict["etl_refresh_error"] == "etl promote boom"
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-etl-boom'").fetchone()[0] == "committed"
    con.close()


# ---------------------------------- #324 _record 尽力面（verdict 承诺）


def test_record_best_effort_locked_returns_error(tmp_path):
    """#324 单元：并发写锁（BEGIN EXCLUSIVE 持锁）下 _record_best_effort
    不抛——失败原文返回（verdict 承诺面），锁释放后恢复正常记录。"""
    repo = _mk_repo(tmp_path)
    facts = _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    con = sqlite3.connect(facts)
    con.execute(
        "INSERT INTO transactions (tid, kind, declared_moves, status, payload_json)"
        " VALUES ('tx-l', 'T1', '[]', 'running', '{}')"
    )
    con.commit()
    lock = sqlite3.connect(facts)
    lock.execute("BEGIN EXCLUSIVE")
    try:
        err = s6_transact._record_best_effort(facts, {"id": "tx-l"}, "committed", [])
        assert err is not None
        assert "locked" in err.lower()
    finally:
        lock.rollback()
        lock.close()
    assert s6_transact._record_best_effort(facts, {"id": "tx-l"}, "committed", []) is None
    con2 = sqlite3.connect(facts)
    assert con2.execute("SELECT status FROM transactions WHERE tid = 'tx-l'").fetchone()[0] == "committed"
    con2.close()
    con.close()


def test_record_best_effort_normal_records(tmp_path):
    """#324 单元：正常路径 _record_best_effort 返回 None 且 transactions
    状态更新+gate_results 落行（尽力面不吞正常记录）。"""
    repo = _mk_repo(tmp_path)
    facts = _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    con = sqlite3.connect(facts)
    con.execute(
        "INSERT INTO transactions (tid, kind, declared_moves, status, payload_json)"
        " VALUES ('tx-n', 'T1', '[]', 'running', '{}')"
    )
    con.commit()
    con.close()
    gates = [{"gate": "G4", "status": "pass", "detail": {}}]
    assert s6_transact._record_best_effort(facts, {"id": "tx-n"}, "committed", gates) is None
    con = sqlite3.connect(facts)
    assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-n'").fetchone()[0] == "committed"
    assert con.execute("SELECT COUNT(*) FROM gate_results").fetchone()[0] == 1
    con.close()


def _locked_record(con, tx_, status, gates):
    raise sqlite3.OperationalError("database is locked")


def test_transact_needs_confirmation_record_failure_verdict_written(tmp_path, monkeypatch):
    """#324：finish 路径 _record 失败（并发锁崩）不抹 verdict 承诺——
    verdict 文件必写+record_error 透明（DB 残 running 行，文件即真相）。"""
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    monkeypatch.setattr(s6_transact, "_record", _locked_record)
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-nc",
            "type": "T4",
            "summary": "needs confirm",
            "edits": [{"file": "a.py", "op": "modify", "content": "def old():\n    return 2\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "needs_confirmation"
    assert "database is locked" in verdict["record_error"]
    file_verdict = json.loads((repo / ".vrp" / "verdicts" / "tx-nc.json").read_text(encoding="utf-8"))
    assert file_verdict["status"] == "needs_confirmation"
    assert "database is locked" in file_verdict["record_error"]
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-nc'").fetchone()[0] == "running"
    con.close()


def test_transact_committed_record_failure_verdict_written(tmp_path, monkeypatch):
    """#324：committed 主路径 _record 失败——commit 是既成事实，verdict
    committed 必写+record_error 透明（DB 残 running 行诚实）。"""
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    _patch_pipeline(monkeypatch, [("f2", "p.a.new")])
    monkeypatch.setattr(s6_transact, "_record", _locked_record)
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-cr",
            "type": "T1",
            "summary": "record fails",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    verdict = s6_transact.transact(repo, tx, "proj")
    assert verdict["status"] == "committed"
    assert "database is locked" in verdict["record_error"]
    assert verdict["commit"]
    file_verdict = json.loads((repo / ".vrp" / "verdicts" / "tx-cr.json").read_text(encoding="utf-8"))
    assert file_verdict["status"] == "committed"
    assert "database is locked" in file_verdict["record_error"]
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    assert con.execute("SELECT status FROM transactions WHERE tid = 'tx-cr'").fetchone()[0] == "running"
    con.close()


def test_transact_ki_after_commit_record_failure_verdict_written(tmp_path, monkeypatch):
    """#324：KI commit-completed 分支 _record 失败——KI 重抛语义保留且
    committed verdict 必写+record_error 透明。"""
    repo = _mk_repo(tmp_path)
    _mk_facts(repo, [("f1", "p.a.old", "old", "a.py")])
    _patch_pipeline(monkeypatch, [("f2", "p.a.new")])
    real_commit = s6_transact.git_commit_all

    def commit_then_ki(repo_, message):
        real_commit(repo_, message)
        raise KeyboardInterrupt()

    monkeypatch.setattr(s6_transact, "git_commit_all", commit_then_ki)
    monkeypatch.setattr(s6_transact, "_record", _locked_record)
    tx = _write_tx(
        tmp_path,
        {
            "id": "tx-ki-cr",
            "type": "T1",
            "summary": "ki record fails",
            "declared_moves": [{"from": "p.a.old", "to": "p.a.new"}],
            "edits": [{"file": "a.py", "op": "modify", "content": "def new():\n    return 1\n"}],
        },
    )
    with pytest.raises(KeyboardInterrupt):
        s6_transact.transact(repo, tx, "proj")
    verdict = json.loads((repo / ".vrp" / "verdicts" / "tx-ki-cr.json").read_text(encoding="utf-8"))
    assert verdict["status"] == "committed"
    assert verdict["interrupted"] == "commit-completed-before-interrupt"
    assert "database is locked" in verdict["record_error"]


# ---------------------------------- #325 _gate_g4 链式中转名前置检测


def _g4_tx(moves, tx_type="T1"):
    return {
        "id": "g4",
        "type": tx_type,
        "summary": "",
        "declared_moves": [{"from": f, "to": t} for f, t in moves],
        "edits": [],
    }


def test_gate_g4_chained_relay_rejected_clear_reason():
    """#325：链式中转（a->b->c，净 a->c）前置拒绝 reason=chained-moves
    点名中转名——修前误报 "declared to missing in post facts: b"
    （误导性归因；行为保守不变，信息质量修复）。"""
    p = "proj.mod"
    moves = [(p + ".a", p + ".b"), (p + ".b", p + ".c")]
    ok, detail = s6_transact._gate_g4(_g4_tx(moves), {p + ".a"}, {p + ".c"}, [], [])
    assert not ok
    assert detail["reason"] == "chained-moves"
    assert detail["relay"] == [p + ".b"]
    assert "relay/occupied names" in detail["detail"]


def test_gate_g4_chained_displace_rejected():
    """#325：腾位链（原 b 先改 c 腾位，a 顶入 b）同归 chained-moves。"""
    p = "proj.mod"
    moves = [(p + ".a", p + ".b"), (p + ".b", p + ".c")]
    pre_edges = [(p + ".a", "CALLS", p + ".b")]
    post_edges = [(p + ".b", "CALLS", p + ".c")]
    ok, detail = s6_transact._gate_g4(_g4_tx(moves), {p + ".a", p + ".b"}, {p + ".b", p + ".c"}, pre_edges, post_edges)
    assert not ok
    assert detail["reason"] == "chained-moves"
    assert detail["relay"] == [p + ".b"]


def test_gate_g4_swap_rejected_as_overlapping():
    """#325：swap（a<->b）名字域交叠双侧点名——单发快照不可判定同归
    chained-moves（修前 undeclared-change 模糊归因）。"""
    p = "proj.mod"
    moves = [(p + ".a", p + ".b"), (p + ".b", p + ".a")]
    ok, detail = s6_transact._gate_g4(_g4_tx(moves), {p + ".a", p + ".b"}, {p + ".a", p + ".b"}, [], [])
    assert not ok
    assert detail["reason"] == "chained-moves"
    assert sorted(detail["relay"]) == [p + ".a", p + ".b"]


def test_gate_g4_identity_move_still_undeclared():
    """#325：identity（a->a）不误归 chained（identity 豁免）——保持原
    undeclared-change 路径（deep identity 锁定零翻转）。"""
    p = "proj.mod"
    qn = p + ".same"
    ok, detail = s6_transact._gate_g4(_g4_tx([(qn, qn)]), {qn}, {qn}, [], [])
    assert not ok
    assert detail["reason"] == "undeclared-change"


def test_gate_g4_parallel_renames_unaffected():
    """#325：并行独立重命名（cross-rename 同构）零误伤——relay 检测
    只拦名字域交叠，from/to 不相交的合法批量重命名原路径全绿。"""
    p = "proj.mod"
    moves = [(p + ".a", p + ".x"), (p + ".b", p + ".y")]
    pre_qns = {p + ".a", p + ".b", p + ".z"}
    pre_edges = [
        (p + ".a", "CALLS", p + ".b"),
        (p + ".b", "CALLS", p + ".a"),
        (p + ".a", "CALLS", p + ".z"),
    ]
    post_qns = {p + ".x", p + ".y", p + ".z"}
    post_edges = [
        (p + ".x", "CALLS", p + ".y"),
        (p + ".y", "CALLS", p + ".x"),
        (p + ".x", "CALLS", p + ".z"),
    ]
    ok, detail = s6_transact._gate_g4(_g4_tx(moves), pre_qns, post_qns, pre_edges, post_edges)
    assert ok, detail

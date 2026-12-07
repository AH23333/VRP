"""EE1+EE2（#246，构想v14）：s2_secscan 内置 sink 登记表 + 入口可达性。

钉面：registry schema、命中行号/payload 键、安全形零误报（SafeLoader/
参数化 SQL/shell=False/sha256/方法调用 eval 不误报）、test 树与 IGNORE_DIRS
排除、同库重扫幂等（DELETE+INSERT 确定性）、EE2 可达链（模块级入口→
helper 链、孤儿不可达、模块级 sink 自身即入口）。
"""

import json
import warnings
from pathlib import Path

from vrp.s2_secscan import FINDINGS_SOURCE, SEVERITY, SINK_REGISTRY, scan

RISKY = '''import hashlib
import os
import pickle
import subprocess
import tempfile

import requests
import yaml


def risky(query, data, cursor, url):
    eval("1 + 1")
    pickle.loads(data)
    yaml.load(data)
    subprocess.run("ls", shell=True)
    requests.get(url, verify=False)
    tempfile.mktemp()
    cursor.execute("SELECT * FROM t WHERE q = " + query)
    cursor.execute(f"SELECT * FROM t WHERE q = {query}")
    os.system("ls")
    return hashlib.md5(data).hexdigest()
'''

SAFE = '''import hashlib
import subprocess
import yaml


def clean(cursor, data):
    yaml.load(data, Loader=yaml.SafeLoader)
    subprocess.run(["ls", "-l"])
    subprocess.run(["ls"], shell=False)
    cursor.execute("SELECT 1")
    cursor.execute("SELECT * FROM t WHERE q = ?", (data,))
    cursor.execute("SELECT * " + "FROM t")
    hashlib.sha256(data)
    hashlib.new("sha256")
    registry.eval("x")
    total = 1 + 2
    return total
'''

REACH = '''import os


def entry():
    helper()


def helper():
    eval("x")


def orphan():
    os.system("ls")


eval("boot")
'''


def _write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _rows(con):
    return con.execute(
        "SELECT pathology, kind, source, anchor_fid, file_path, start_line, end_line, payload_json"
        " FROM findings WHERE source = ? ORDER BY file_path, start_line, payload_json",
        (FINDINGS_SOURCE,),
    ).fetchall()


# ---------- EE1：登记表 schema ----------


def test_registry_schema():
    assert len(SINK_REGISTRY) == 9
    ids = [r["rule_id"] for r in SINK_REGISTRY]
    assert len(set(ids)) == len(ids), "registry rule_id must be unique"
    for rule in SINK_REGISTRY:
        rid = rule["rule_id"]
        assert rid.startswith("py-sec-"), rid
        assert rule["severity"] == SEVERITY[rid], f"{rid} severity drift"
        assert rule["severity"] in ("high", "medium", "low"), rid
        assert rule["summary"], f"{rid} empty summary"


# ---------- EE1：检测与 payload ----------


def test_scan_hits_lines_and_payload(facts_db, tmp_path):
    _write(tmp_path, "src/app.py", RISKY)
    result = scan(facts_db, tmp_path)

    assert result["per_rule"] == {
        "py-sec-eval-exec": 1,
        "py-sec-unsafe-deserialize": 2,
        "py-sec-shell-true": 1,
        "py-sec-request-no-verify": 1,
        "py-sec-mktemp": 1,
        "py-sec-sql-concat": 1,
        "py-sec-sql-interp": 1,
        "py-sec-os-system": 1,
        "py-sec-weak-hash": 1,
    }
    assert result["total"] == 10
    assert result["files_scanned"] == 1
    assert result["skipped_syntax"] == 0

    rows = _rows(facts_db)
    assert len(rows) == 10
    lines = {r[5] for r in rows}
    assert lines == {12, 13, 14, 15, 16, 17, 18, 19, 20, 21}
    for row in rows:
        assert row[0] == "P5"
        assert row[1] == "security-candidate"
        assert row[2] == FINDINGS_SOURCE
        assert row[3] is None  # 无 symbols：anchor None
        assert row[6] >= row[5]
        payload = json.loads(row[7])
        assert payload["rule_id"] in SEVERITY
        assert payload["severity"] == SEVERITY[payload["rule_id"]]
        assert payload["language"] == "py"
        assert payload["evidence"]
        assert payload["reachable_from_entry"] is False
        assert payload["entry_chain"] is None

    eval_row = next(r for r in rows if r[5] == 12)
    assert json.loads(eval_row[7])["rule_id"] == "py-sec-eval-exec"
    assert "eval" in json.loads(eval_row[7])["evidence"]


def test_scan_safe_forms_zero_findings(facts_db, tmp_path):
    _write(tmp_path, "src/clean.py", SAFE)
    result = scan(facts_db, tmp_path)
    assert result["total"] == 0
    assert result["per_rule"] == {}
    assert result["files_scanned"] == 1
    assert _rows(facts_db) == []


def test_scan_excludes_test_and_ignored_trees(facts_db, tmp_path):
    _write(tmp_path, "src/prod.py", "def f():\n    eval('x')\n")
    _write(tmp_path, "tests/test_leak.py", "def g():\n    eval('x')\n")
    _write(tmp_path, "node_modules/mod.py", "def h():\n    eval('x')\n")
    result = scan(facts_db, tmp_path)
    assert result["total"] == 1
    assert result["skipped_test"] == 1
    rows = _rows(facts_db)
    assert len(rows) == 1
    assert rows[0][4] == "src/prod.py"


def test_scan_skips_unparseable_file(facts_db, tmp_path):
    _write(tmp_path, "src/broken.py", "def f(:\n    eval('x')\n")
    _write(tmp_path, "src/ok.py", "def g():\n    eval('y')\n")
    result = scan(facts_db, tmp_path)
    assert result["total"] == 1
    assert result["skipped_syntax"] == 1
    assert result["files_scanned"] == 1
    rows = _rows(facts_db)
    assert rows[0][4] == "src/ok.py"


def test_scan_idempotent_rerun_identical(facts_db, tmp_path):
    _write(tmp_path, "src/app.py", RISKY)
    first = scan(facts_db, tmp_path)
    rows_first = _rows(facts_db)
    second = scan(facts_db, tmp_path)
    assert second == first
    assert _rows(facts_db) == rows_first


def test_sql_tier_split_fp_classes_pinned(facts_db, tmp_path):
    """#247 分层裁决钉面：经典 + 拼接/% 格式化=high（含 s7 系 %-join 占位符
    形态——有意留 high 不静默吞候选，数据流级精度=EE3 触发证据记档）；
    f-string 插值=low；双常量拼接编译期可证安全=不报。"""
    _write(
        tmp_path,
        "src/tiers.py",
        "def f(cursor, q, chunk):\n"
        '    cursor.execute("SELECT * FROM t WHERE q = " + q)\n'
        '    cursor.execute("SELECT * FROM t WHERE q = %s" % q)\n'
        '    cursor.execute("SELECT fid FROM s WHERE fid IN (%s)" % ",".join("?" * len(chunk)), chunk)\n'
        '    cursor.execute(f"SELECT * FROM t WHERE q = {q}")\n'
        "    cursor.execute(f\"SELECT * FROM s WHERE fid IN ({','.join('?' for _ in chunk)})\", chunk)\n"
        '    cursor.execute("SELECT 1 " + "FROM t")\n',
    )
    result = scan(facts_db, tmp_path)
    assert result["per_rule"]["py-sec-sql-concat"] == 3
    assert result["per_rule"]["py-sec-sql-interp"] == 2
    assert result["total"] == 5
    by_line = {r[5]: json.loads(r[7])["rule_id"] for r in _rows(facts_db)}
    assert by_line == {
        2: "py-sec-sql-concat",
        3: "py-sec-sql-concat",
        4: "py-sec-sql-concat",
        5: "py-sec-sql-interp",
        6: "py-sec-sql-interp",
    }
    severities = {json.loads(r[7])["rule_id"]: json.loads(r[7])["severity"] for r in _rows(facts_db)}
    assert severities["py-sec-sql-concat"] == "high"
    assert severities["py-sec-sql-interp"] == "low"


# ---------- EE2：入口可达性 ----------


def _seed_reach(con):
    rows = [
        ("fid-mod", "src.app", "app", "Module", "src/app.py", 1, 16),
        ("fid-entry", "src.app.entry", "entry", "Function", "src/app.py", 4, 5),
        ("fid-helper", "src.app.helper", "helper", "Function", "src/app.py", 8, 9),
        ("fid-orphan", "src.app.orphan", "orphan", "Function", "src/app.py", 12, 13),
    ]
    for fid, qn, name, label, fp, start, end in rows:
        con.execute(
            "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (fid, "proj", qn, label, name, fp, start, end, "h"),
        )
    con.execute(
        "INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES ('fid-mod','fid-entry','CALLS','seed')"
    )
    con.execute(
        "INSERT INTO edges (src_fid, dst_fid, type, evidence) VALUES ('fid-entry','fid-helper','CALLS','seed')"
    )
    con.commit()


def test_entry_reachability_chain(facts_db, tmp_path):
    _write(tmp_path, "src/app.py", REACH)
    _seed_reach(facts_db)

    result = scan(facts_db, tmp_path)
    assert result["total"] == 3
    assert result["anchored"] == 3
    assert result["reachable"] == 2

    rows = _rows(facts_db)
    by_line = {r[5]: r for r in rows}

    # helper 内 eval：链 入口 Module → entry → helper
    helper_hit = by_line[9]
    assert helper_hit[3] == "fid-helper"
    payload = json.loads(helper_hit[7])
    assert payload["reachable_from_entry"] is True
    assert payload["entry_chain"] == ["src.app", "src.app.entry", "src.app.helper"]

    # orphan 内 os.system：不在可达集
    orphan_hit = by_line[13]
    assert orphan_hit[3] == "fid-orphan"
    payload = json.loads(orphan_hit[7])
    assert payload["reachable_from_entry"] is False
    assert payload["entry_chain"] is None

    # 模块级 eval：锚=Module 自身即入口（距离 0，链=[自身]）
    boot_hit = by_line[16]
    assert boot_hit[3] == "fid-mod"
    payload = json.loads(boot_hit[7])
    assert payload["reachable_from_entry"] is True
    assert payload["entry_chain"] == ["src.app"]


# ---------- #279：invalid escape 零 SyntaxWarning 泄漏 ----------


def test_scan_invalid_escape_file_no_syntax_warning_leak(facts_db, tmp_path):
    r"""被扫文件 invalid escape（'\d' '\*' 等）只产 SyntaxWarning 不影响解析。

    零泄漏（不泄 CLI stderr 污染人读面——complexity.scan_py_file 同族）
    且文件照常计数入 files_scanned、不误入 skipped_syntax。
    """
    _write(
        tmp_path,
        "src/legacy.py",
        "RX = '\\d+\\.\\*'\n\n\ndef f():\n    return RX\n",
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = scan(facts_db, tmp_path)
    assert not [w for w in caught if issubclass(w.category, SyntaxWarning)]
    assert result["files_scanned"] == 1
    assert result["skipped_syntax"] == 0
    assert result["total"] == 0


# ---------- #286：_classify_call 语义边界（yaml 族扩面/弱哈希豁免） ----------


def test_yaml_unsafe_and_full_load_family_detected(facts_db, tmp_path):
    """#286：PyYAML 5.1+ 官方 unsafe_load/full_load（含 _all 变体）漏检修复
    （修复前 attr!="load" 直接漏——B506 同查这族；探针 4 MISS 实锤）。"""
    _write(
        tmp_path,
        "src/y.py",
        "import yaml\n\n\n"
        "def f(data):\n"
        "    yaml.unsafe_load(data)\n"
        "    yaml.full_load(data)\n"
        "    yaml.unsafe_load_all(data)\n"
        "    yaml.full_load_all(data)\n",
    )
    result = scan(facts_db, tmp_path)
    assert result["per_rule"] == {"py-sec-unsafe-deserialize": 4}
    assert result["total"] == 4


def test_yaml_load_all_without_safe_loader_detected(facts_db, tmp_path):
    """#286：yaml.load_all 与 load 对称——无安全 Loader 命中、SafeLoader 豁免。"""
    _write(
        tmp_path,
        "src/ya.py",
        "import yaml\n\n\n"
        "def f(docs):\n"
        "    yaml.load_all(docs)\n"
        "    yaml.load_all(docs, Loader=yaml.SafeLoader)\n",
    )
    result = scan(facts_db, tmp_path)
    assert result["per_rule"] == {"py-sec-unsafe-deserialize": 1}
    rows = _rows(facts_db)
    assert rows[0][5] == 5  # load_all 无 Loader 行


def test_weak_hash_usedforsecurity_false_exempt(facts_db, tmp_path):
    """#286：hashlib 官方 usedforsecurity=False 非安全用途豁免（B324 尊重该
    参数——修复前照报=误报方向，安全扫描器最危险方向是噪音淹没真候选）；
    True/缺省照报（豁免仅显式 False，1 is True 恒等纪律同 shell/verify 面）。"""
    _write(
        tmp_path,
        "src/h.py",
        "import hashlib\n\n\n"
        "def f(data):\n"
        '    hashlib.md5(data, usedforsecurity=False)\n'
        '    hashlib.sha1(data, usedforsecurity=False)\n'
        '    hashlib.new("md5", usedforsecurity=False)\n'
        "    hashlib.md5(data)\n"
        "    hashlib.md5(data, usedforsecurity=True)\n",
    )
    result = scan(facts_db, tmp_path)
    assert result["per_rule"] == {"py-sec-weak-hash": 2}  # 缺省+True 照报
    rows = _rows(facts_db)
    assert {r[5] for r in rows} == {8, 9}


def test_gitignored_files_skipped(facts_db, tmp_path):
    """git 仓：.gitignored py 不进 sink 面（自仓 dogfood：verify/ 语料
    +work/archive 曾贡献 166 findings 越界）——skipped_ignored 审计可见。"""
    from tests.git_helpers import _git, _init_repo

    repo = _init_repo(tmp_path)
    (repo / ".gitignore").write_text("corpus/**\n", encoding="utf-8")
    (repo / "app.py").write_text(RISKY, encoding="utf-8")
    (repo / "corpus").mkdir()
    (repo / "corpus" / "leak.py").write_text(RISKY, encoding="utf-8")
    _git(repo, "add", "-A")

    result = scan(facts_db, repo)
    assert result["skipped_ignored"] == 1
    files = {
        r[0]
        for r in facts_db.execute(
            "SELECT DISTINCT file_path FROM findings WHERE source = ?", (FINDINGS_SOURCE,)
        ).fetchall()
    }
    assert files == {"app.py"}

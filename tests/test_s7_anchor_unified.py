# -*- coding: utf-8 -*-
"""s7 七引擎锚定语义统一测试：覆盖违例行所属符号优先，无则回退文件首符号。

对齐 s7_enforce._anchor_for（Python/lint-imports 路径）的两段式参照语义：
- 覆盖段：start_line <= 违例行 <= end_line 的最早符号
- 回退段：该文件首符号；end_line 为 NULL 的符号不参与覆盖匹配（与参照一致）
"""
import sqlite3

import pytest

from vrp.s7_enforce_c import _write_findings as _wf_c
from vrp.s7_enforce_clj import _write_findings as _wf_clj
from vrp.s7_enforce_go import _write_findings as _wf_go
from vrp.s7_enforce_java import _write_findings as _wf_java
from vrp.s7_enforce_r import _write_findings as _wf_r
from vrp.s7_enforce_rs import _write_findings as _wf_rs
from vrp.s7_enforce_ruby import _write_findings as _wf_ruby

ENGINES = [
    ("go", _wf_go),
    ("java", _wf_java),
    ("clj", _wf_clj),
    ("rs", _wf_rs),
    ("ruby", _wf_ruby),
    ("r", _wf_r),
    ("c", _wf_c),
]


def _mkdb() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.execute(
        "CREATE TABLE symbols (fid TEXT, file_path TEXT, start_line INTEGER, end_line INTEGER)"
    )
    con.execute(
        "CREATE TABLE findings (pathology, kind, source, anchor_fid, related_fid,"
        " file_path, start_line, end_line, payload_json)"
    )
    # x.*：sym_a [1,5] + sym_b [7,10]，间隙行 6
    con.execute("INSERT INTO symbols VALUES ('sym_a','x.go',1,5)")
    con.execute("INSERT INTO symbols VALUES ('sym_b','x.go',7,10)")
    # y.go：sym_first [1,2] + sym_n [7,NULL]——NULL end_line 不参与覆盖匹配
    con.execute("INSERT INTO symbols VALUES ('sym_first','y.go',1,2)")
    con.execute("INSERT INTO symbols VALUES ('sym_n','y.go',7,NULL)")
    con.commit()
    return con


def _v(file_path: str, line: int | None) -> dict:
    return {
        "contract": "c1",
        "source_layer": "core",
        "forbidden_layer": "interface",
        "importer": "mod.a",
        "imported": "mod.b",
        "chain": ["mod.a", "mod.b"],
        "line": line,
        "file_path": file_path,
    }


def _one(wf, con, v) -> tuple:
    out = wf(con, [v], "ok")
    row = con.execute("SELECT anchor_fid, start_line FROM findings").fetchone()
    assert row is not None
    return row[0], row[1], out


@pytest.mark.parametrize("name,wf", ENGINES, ids=[n for n, _ in ENGINES])
def test_anchor_covering_first_then_fallback(name, wf):
    con = _mkdb()
    # 面一（红）：违例行 8 落 sym_b [7,10] 内 → 锚 sym_b 非 sym_a；finding 行号=违例行
    anchor, line, out = _one(wf, con, _v("x.go", 8))
    assert anchor == "sym_b"
    assert line == 8
    assert out["anchored"] == 1
    # 面二：间隙行 6 无覆盖符号 → 回退首符号 sym_a
    anchor, line, out = _one(wf, con, _v("x.go", 6))
    assert anchor == "sym_a"
    assert line == 6
    # 面三：line=None → 锚首符号且 finding 行号回退首符号行号 1
    anchor, line, out = _one(wf, con, _v("x.go", None))
    assert anchor == "sym_a"
    assert line == 1
    # 面四：end_line NULL 符号不参与覆盖匹配（行 8 落 sym_n [7,NULL] 内）→ 回退 sym_first
    anchor, line, out = _one(wf, con, _v("y.go", 8))
    assert anchor == "sym_first"
    assert line == 8
    # 面五：无符号文件 → anchor None + anchored 0 + 行号保持违例行
    anchor, line, out = _one(wf, con, _v("z.go", 3))
    assert anchor is None
    assert line == 3
    assert out["anchored"] == 0
    con.close()

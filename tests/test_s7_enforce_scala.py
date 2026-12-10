"""S7 Scala 执法引擎单元 + 内置解析器 E2E（真仓 dogfood 见 work/scala-enforce-probe）。

引擎无外部执法器（内置源级 package/import 解析器），quick 层直接跑真解析——
mock 只用于超时分支。
"""

import json
import shutil
import sqlite3
from pathlib import Path

from vrp import cli, s7_enforce, s7_enforce_scala

SCHEMA = Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql"

SCALA_CONTAINERS = {"core-mod": ["com.demo.store"], "iface-mod": ["com.demo.api"]}

# 两层：core(com.demo.store) ← interface(com.demo.api)；违例 = store 上向 import api
SCALA_STRUCTURE = json.dumps(
    {
        "modules": [
            {"module_id": "core-mod", "name": "存储", "responsibility": "存", "symbol_fids": ["f1"], "layer": "core"},
            {"module_id": "iface-mod", "name": "接口", "responsibility": "面", "symbol_fids": ["f2"], "layer": "interface"},
        ],
        "layers": [
            {"name": "core", "may_depend_on": []},
            {"name": "interface", "may_depend_on": ["core"]},
        ],
    },
    ensure_ascii=False,
)


def _mk_scala_repo(tmp_path: Path, structure: str | None = SCALA_STRUCTURE) -> Path:
    repo = tmp_path / "srepo"
    (repo / ".vrp").mkdir(parents=True)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f1', 'p', 'com.demo.store.Storage', 'Class', 'Storage', 'src/main/scala/com/demo/store/Storage.scala', 5, 7, 'h')"
    )
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f2', 'p', 'com.demo.api.Handler', 'Class', 'Handler', 'src/main/scala/com/demo/api/Handler.scala', 3, 5, 'h')"
    )
    con.execute("INSERT INTO meta (key, value) VALUES ('git_head', '')")
    if structure is not None:
        con.execute(
            "INSERT INTO structure (payload_json, status, created_at) VALUES (?, 'active', 't')",
            (structure,),
        )
    con.commit()
    con.close()
    base = repo / "src" / "main" / "scala" / "com" / "demo"
    (base / "store").mkdir(parents=True)
    (base / "api").mkdir(parents=True)
    (base / "api" / "Handler.scala").write_text(
        "package com.demo.api\n\nclass Handler {\n    def handle(): String = \"h\"\n}\n",
        encoding="utf-8",
    )
    # 违例：第 3 行 import com.demo.api（import 行号锚定目标）
    (base / "store" / "Storage.scala").write_text(
        "package com.demo.store\n\n"
        "import com.demo.api.Handler\n\n"
        "class Storage {\n"
        "    def get(): String = new Handler().handle()\n"
        "}\n",
        encoding="utf-8",
    )
    return repo


def _con(repo: Path) -> sqlite3.Connection:
    return sqlite3.connect(repo / ".vrp" / "facts.db")


# ------------------------------------------------------------------ unit


def test_blank_noncode():
    src = (
        "val a = 1 // line\n"
        'val b = "x/*y*/z"; /* outer /* nested */ still */ val c = 3\n'
        'val t = """\ntext block "q" /* no */\n""";\n'
        'val four = """q""""; val after = 1\n'
        "val ch = '\\n'; val sym = 'foo\n"
        'val s = s"interp $name"\n'
    )
    out = s7_enforce_scala._blank_noncode(src)
    assert out.splitlines()[0].startswith("val a = 1")  # 行注释空白化保行号
    assert '"x/*y*/z"' not in out  # 字符串整体空白化
    assert "text block" not in out  # 三引号字符串空白化（换行保留）
    assert "outer" not in out and "still" not in out  # 嵌套块注释整段空白化
    assert "val c = 3" in out  # 嵌套注释闭合后代码保留
    assert "val after" in out  # 4 连引号收尾：内容归属第 1 枚，不吞后续代码
    assert "'\\n'" not in out  # 字符字面量空白化
    assert "foo" in out  # 'symbol 无闭合引号 → 短距回退不吞
    assert "interp" not in out  # 插值字符串整体空白化


def test_parse_package_and_imports():
    blanked = s7_enforce_scala._blank_noncode(
        "package com.demo.store\n"
        "// import com.fake.One;\n"
        "/* import com.fake.Two */\n"
        'val s = "import com.fake.Three"\n'
        'val t = """import com.fake.Four"""\n'
        "import java.util.List\n"  # 外部：仍解析（解析阶段决定内外）
        "import com.demo.api.Handler\n"
        "import com.demo.api._\n"  # Scala 2 通配：随链捕获
        "import com.demo.api.*\n"  # Scala 3 通配：* 不入链
        "import com.demo.api.{C, D}\n"  # 选择器：链后截断
        "import com.demo.api.{C => D}\n"  # 重命名：链后截断
        "import com.demo.api.Handler._\n"  # 成员通配：随链捕获
    )
    assert s7_enforce_scala._parse_package(blanked) == "com.demo.store"
    rows = s7_enforce_scala._iter_imports(blanked)
    assert rows == [
        ("java.util.List", 6),
        ("com.demo.api.Handler", 7),
        ("com.demo.api._", 8),
        ("com.demo.api", 9),
        ("com.demo.api", 10),
        ("com.demo.api", 11),
        ("com.demo.api.Handler._", 12),
    ]  # 伪 import（注释/字符串/三引号串）不出现；通配/选择器统一剥壳


def test_parse_package_packaging_block():
    blanked = s7_enforce_scala._blank_noncode(
        "package com.probe.store {\n"
        "  class Storage {\n"
        "    def get(): String = \"s\"\n"
        "  }\n"
        "}\n"
    )
    assert s7_enforce_scala._parse_package(blanked) == "com.probe.store"


def test_parse_package_nested_chain():
    blanked = s7_enforce_scala._blank_noncode(
        "package com {\n"
        "  package demo {\n"
        "    package probe {\n"
        "      class Storage\n"
        "    }\n"
        "  }\n"
        "}\n"
    )
    assert s7_enforce_scala._parse_package(blanked) == "com.demo.probe"  # 嵌套链拼接首链


def test_parse_package_multiple_blocks_first():
    blanked = s7_enforce_scala._blank_noncode(
        "package com.first {\n  class A\n}\n"
        "package com.second {\n  class B\n}\n"
    )
    assert s7_enforce_scala._parse_package(blanked) == "com.first"  # 多 packaging 块取首个声明


def test_parse_package_plain_with_code_braces():
    blanked = s7_enforce_scala._blank_noncode(
        "package com.probe.store\n\n"
        "object Holder {\n  val m = scala.collection.mutable.Map.empty[String, Int]\n}\n"
    )
    assert s7_enforce_scala._parse_package(blanked) == "com.probe.store"  # 类体花括号不误判 packaging


def test_parse_package_object_clause_excluded():
    """package object 子句不误捕获 object 包名段（review 批修正回归）。"""
    blanked = s7_enforce_scala._blank_noncode(
        "package com.probe {\n"
        "  package object utils {\n"
        "    val x = 1\n"
        "  }\n"
        "}\n"
    )
    assert s7_enforce_scala._parse_package(blanked) == "com.probe"  # 修复前 com.probe.object
    blanked = s7_enforce_scala._blank_noncode(
        "package a {\n"
        "  package b {\n"
        "    package object c {\n"
        "      val x = 1\n"
        "    }\n"
        "  }\n"
        "}\n"
    )
    assert s7_enforce_scala._parse_package(blanked) == "a.b"  # 修复前 a.b.object
    blanked = s7_enforce_scala._blank_noncode(
        "package com.probe\n"
        "package object utils {\n"
        "  val x = 1\n"
        "}\n"
    )
    assert s7_enforce_scala._parse_package(blanked) == "com.probe"  # flat+package object 首匹配


def test_parse_package_objectx_legal_name():
    """package objectx 是合法包名（objectx 非 object 关键字）——\b 边界不误伤。"""
    blanked = s7_enforce_scala._blank_noncode(
        "package objectx {\n  val x = 1\n}\n"
    )
    assert s7_enforce_scala._parse_package(blanked) == "objectx"


def test_iter_imports_same_line_only():
    """import/package 目标与关键字同行（Scala 换行即语句终止——残缺跨行不产伪边/伪包）。"""
    blanked = s7_enforce_scala._blank_noncode(
        "import\n"  # 残缺：import 后换行（非法 Scala——两语句非一）
        "com.fake.Target\n"
        "import real.One\n"
        "package\n"  # 残缺：package 后换行
        "com.fake.Pkg\n"
    )
    rows = s7_enforce_scala._iter_imports(blanked)
    assert rows == [("real.One", 3)]  # 修复前 com.fake.Target 在行 1 被捕获
    assert s7_enforce_scala._parse_package(blanked) is None  # 修复前 com.fake.Pkg 在行 4 被捕获


def test_iter_imports_bom_immune():
    """源文件首 BOM 免疫（review 批 BOM 盲区核查结论）。"""
    blanked = s7_enforce_scala._blank_noncode("\ufeffimport com.probe.A\n")
    assert s7_enforce_scala._iter_imports(blanked) == [("com.probe.A", 1)]
    blanked = s7_enforce_scala._blank_noncode("\ufeffpackage com.probe\n")
    assert s7_enforce_scala._parse_package(blanked) == "com.probe"


def test_resolve_import_longest_prefix():
    packages = {"com.demo", "com.demo.api", "com.demo.store", "com.other"}
    assert s7_enforce_scala._resolve_import("com.demo.api.Handler", packages) == "com.demo.api"
    assert s7_enforce_scala._resolve_import("com.demo.api.Nested.Inner", packages) == "com.demo.api"
    assert s7_enforce_scala._resolve_import("com.demo.api._", packages) == "com.demo.api"  # Scala 2 通配前缀剥落
    assert s7_enforce_scala._resolve_import("com.demo.api.Handler._", packages) == "com.demo.api"  # 成员通配
    assert s7_enforce_scala._resolve_import("com.demo.api", packages) == "com.demo.api"
    assert s7_enforce_scala._resolve_import("java.util.List", packages) is None  # 外部
    assert s7_enforce_scala._resolve_import("scala.collection.immutable.List", packages) is None
    assert s7_enforce_scala._resolve_import("com.external.Foo", packages) is None


def test_scan_scala_packages_tests_and_skip_dirs(tmp_path):
    repo = tmp_path / "proj"
    main = repo / "src" / "main" / "scala" / "com" / "x"
    test = repo / "src" / "test" / "scala" / "com" / "x"
    gen = repo / "target" / "generated-sources" / "com" / "x"
    (main / "store").mkdir(parents=True)
    (test / "store").mkdir(parents=True)
    (gen).mkdir(parents=True)
    (main / "store" / "Storage.scala").write_text(
        "package com.x.store\nimport com.x.api.Api\n", encoding="utf-8"
    )
    (main / "api").mkdir()
    (main / "api" / "Api.scala").write_text("package com.x.api\n", encoding="utf-8")
    # 测试源根：包入图但不计 import
    (test / "store" / "StorageSpec.scala").write_text(
        "package com.x.store\nimport com.x.hidden.Forbidden\n", encoding="utf-8"
    )
    # target 产物：整体跳过
    (gen / "Gen.scala").write_text("package com.x.gen\n", encoding="utf-8")
    file_pkg, import_rows, files, tests_excluded, timed_out = s7_enforce_scala.scan_scala(repo)
    assert timed_out is False
    assert file_pkg == {
        "src/main/scala/com/x/store/Storage.scala": "com.x.store",
        "src/main/scala/com/x/api/Api.scala": "com.x.api",
        "src/test/scala/com/x/store/StorageSpec.scala": "com.x.store",
    }  # target 跳过；测试文件包仍入表（叶包可见）
    assert tests_excluded == 1
    assert files == 3
    assert [r["target"] for r in import_rows] == ["com.x.api.Api"]  # 测试 import 不入列
    graph, edges = s7_enforce_scala.build_scala_graph(file_pkg, import_rows)
    assert graph == {"com.x.store": ["com.x.api"], "com.x.api": []}
    assert edges == [
        {"file": "src/main/scala/com/x/store/Storage.scala", "line": 2, "src": "com.x.store", "dst": "com.x.api"}
    ]


def test_scan_scala_ignores_sc_worksheet(tmp_path):
    repo = tmp_path / "proj"
    (repo / "src" / "main" / "scala").mkdir(parents=True)
    (repo / "src" / "main" / "scala" / "Api.scala").write_text(
        "package com.x.api\n", encoding="utf-8"
    )
    # .sc（worksheet/Ammonite）：不匹配 .scala 后缀，不参与执法
    (repo / "src" / "main" / "scala" / "Notebook.sc").write_text(
        "package com.x.worksheet\nimport com.x.api.Api\n", encoding="utf-8"
    )
    file_pkg, import_rows, files, _tests_excluded, timed_out = s7_enforce_scala.scan_scala(repo)
    assert timed_out is False
    assert file_pkg == {"src/main/scala/Api.scala": "com.x.api"}
    assert import_rows == []
    assert files == 1  # .sc 不计入扫描


def test_scan_scala_no_package_orphan(tmp_path):
    repo = tmp_path / "proj"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "Default.scala").write_text(
        "class Default {}\n", encoding="utf-8"  # 无 package 声明（默认包）
    )
    file_pkg, import_rows, files, _tests_excluded, _timed_out = s7_enforce_scala.scan_scala(repo)
    assert file_pkg == {}
    assert import_rows == []
    assert files == 1  # 扫描计数仍诚实


def test_scan_scala_timeout(tmp_path):
    repo = _mk_scala_repo(tmp_path)
    _file_pkg, _import_rows, _files, _tests, timed_out = s7_enforce_scala.scan_scala(repo, timeout=0)
    assert timed_out is True


def test_build_scala_graph_self_and_external_skipped():
    file_pkg = {
        "a/A.scala": "com.a",
        "b/B.scala": "com.b",
    }
    import_rows = [
        {"file": "a/A.scala", "line": 1, "target": "com.a.Same"},  # 同包：无自环
        {"file": "a/A.scala", "line": 2, "target": "com.b.B"},
        {"file": "a/A.scala", "line": 3, "target": "com.b._"},  # 通配解析到同包：另一条边明细
        {"file": "a/A.scala", "line": 4, "target": "scala.util.Random"},  # 外部：跳过
        {"file": "missing/C.scala", "line": 1, "target": "com.b.B"},  # orphan 文件：跳过
    ]
    graph, edges = s7_enforce_scala.build_scala_graph(file_pkg, import_rows)
    assert graph == {"com.a": ["com.b"], "com.b": []}  # 叶包入图
    assert edges == [
        {"file": "a/A.scala", "line": 2, "src": "com.a", "dst": "com.b"},
        {"file": "a/A.scala", "line": 3, "src": "com.a", "dst": "com.b"},
    ]


def test_belongs_parent_package_container():
    assert s7_enforce_scala._belongs("com.probe.store", ["com.probe"])
    assert s7_enforce_scala._belongs("com.probe", ["com.probe"])
    assert not s7_enforce_scala._belongs("com.probex", ["com.probe"])  # 前缀污染
    assert not s7_enforce_scala._belongs("com.other", ["com.probe"])


def test_find_violations_bfs_shortest_chain():
    graph = {"a.x": ["b.x", "mid.x"], "mid.x": ["c.x"], "b.x": ["c.x"], "c.x": [], "w.x": []}
    contracts = [
        {
            "name": "layer: core must not import interface",
            "source_layer": "core",
            "forbidden_layer": "interface",
            "source_modules": ["a.x"],
            "forbidden_modules": ["c.x"],
        }
    ]
    violations = s7_enforce_scala._find_violations(graph, contracts)
    assert len(violations) == 1
    v = violations[0]
    assert v["importer"] == "a.x" and v["imported"] == "c.x"
    assert v["chain"] == ["a.x", "b.x", "c.x"]  # BFS 最短链


def test_find_violations_forbidden_leaf_visible():
    """forbidden 叶包（无出边）必须在图可见——漏叶即假阴。"""
    graph = {"a.x": ["leaf.x"], "leaf.x": []}
    contracts = [{"name": "n", "source_modules": ["a.x"], "forbidden_modules": ["leaf.x"]}]
    violations = s7_enforce_scala._find_violations(graph, contracts)
    assert len(violations) == 1
    assert violations[0]["chain"] == ["a.x", "leaf.x"]


def test_find_violations_none_when_unreachable():
    graph = {"a.x": ["b.x"], "b.x": [], "c.x": []}
    contracts = [{"name": "n", "source_modules": ["a.x"], "forbidden_modules": ["c.x"]}]
    assert s7_enforce_scala._find_violations(graph, contracts) == []


def test_derive_scala_containers(tmp_path):
    repo = _mk_scala_repo(tmp_path)
    con = _con(repo)
    try:
        derived = s7_enforce_scala.derive_scala_containers(repo, con, json.loads(SCALA_STRUCTURE))
    finally:
        con.close()
    assert derived["containers"] == SCALA_CONTAINERS
    assert derived["scala_files"] == 2
    assert derived["orphan_files"] == 0
    assert derived["timed_out"] is False
    assert derived["extensions"] == []


def test_derive_scala_containers_orphans_counted(tmp_path):
    repo = _mk_scala_repo(tmp_path)
    (repo / "src" / "main" / "scala" / "com" / "demo" / "loose.scala").write_text(
        "class Loose {}\n", encoding="utf-8"  # 无 package：orphan
    )
    con = _con(repo)
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f3', 'p', 'demo.Loose', 'Class', 'Loose', 'src/main/scala/com/demo/loose.scala', 1, 1, 'h')"
    )
    con.execute("UPDATE structure SET payload_json = ?", (json.dumps({
        "modules": [
            {"module_id": "core-mod", "name": "存储", "responsibility": "存", "symbol_fids": ["f1", "f3"], "layer": "core"},
            {"module_id": "iface-mod", "name": "接口", "responsibility": "面", "symbol_fids": ["f2"], "layer": "interface"},
        ],
        "layers": [
            {"name": "core", "may_depend_on": []},
            {"name": "interface", "may_depend_on": ["core"]},
        ],
    }, ensure_ascii=False),))
    con.commit()
    try:
        derived = s7_enforce_scala.derive_scala_containers(repo, con, json.loads(con.execute("SELECT payload_json FROM structure").fetchone()[0]))
    finally:
        con.close()
    assert derived["containers"] == SCALA_CONTAINERS  # orphan 不进容器
    assert derived["scala_files"] == 3
    assert derived["orphan_files"] == 1  # 无 package 声明诚实计数


# ------------------------------------------------- run_scala / run() E2E


def test_run_scala_violation_e2e(tmp_path):
    repo = _mk_scala_repo(tmp_path)
    con = _con(repo)
    try:
        out = s7_enforce_scala.run_scala(repo, con, json.loads(SCALA_STRUCTURE), "active", SCALA_CONTAINERS)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["engine"] == "scala-package-parser"
    assert out["contracts"] == 1
    assert out["files"] == 2
    assert out["packages"] == 2
    assert out["tests_excluded"] == 0
    assert out["violations"] == 1
    assert out["findings_written"] == 1
    assert out["anchored"] == 1
    row = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT pathology, kind, source, anchor_fid, file_path, start_line, end_line, payload_json"
        " FROM findings"
    ).fetchone()
    assert row[0] == "P9"
    assert row[1] == "layer-violation"
    assert row[2] == "s7-enforce"
    assert row[3] == "f1"  # Storage.scala 首符号
    assert row[4] == "src/main/scala/com/demo/store/Storage.scala"
    assert row[5] == 3 and row[6] == 3  # 违例 import 行
    payload = json.loads(row[7])
    assert payload["source_layer"] == "core"
    assert payload["forbidden_layer"] == "interface"
    assert payload["importer"] == "com.demo.store"
    assert payload["imported"] == "com.demo.api"
    assert payload["chain"] == ["com.demo.store", "com.demo.api"]
    assert payload["line"] == 3


def test_run_scala_transitive_e2e(tmp_path):
    """store → queue → api：core 层内传递链触达 interface（import-linter forbidden 同义）。"""
    repo = _mk_scala_repo(tmp_path)
    base = repo / "src" / "main" / "scala" / "com" / "demo"
    (base / "queue").mkdir()
    (base / "queue" / "Queue.scala").write_text(
        "package com.demo.queue\n\n"
        "import com.demo.api.Handler\n\n"
        "class Queue {\n"
        "    def work(): String = new Handler().handle()\n"
        "}\n",
        encoding="utf-8",
    )
    (base / "store" / "Storage.scala").write_text(
        "package com.demo.store\n\n"
        "import com.demo.queue.Queue\n\n"
        "class Storage {\n"
        "    def get(): String = new Queue().work()\n"
        "}\n",
        encoding="utf-8",
    )
    structure = json.dumps(
        {
            "modules": [
                {"module_id": "core-mod", "name": "存储", "responsibility": "存", "symbol_fids": ["f1"], "layer": "core"},
                {"module_id": "app-mod", "name": "队列", "responsibility": "队", "symbol_fids": [], "layer": "core"},
                {"module_id": "iface-mod", "name": "接口", "responsibility": "面", "symbol_fids": ["f2"], "layer": "interface"},
            ],
            "layers": [
                {"name": "core", "may_depend_on": []},
                {"name": "interface", "may_depend_on": ["core"]},
            ],
        },
        ensure_ascii=False,
    )
    con = _con(repo)
    con.execute("UPDATE structure SET payload_json = ?", (structure,))
    con.commit()
    payload = json.loads(structure)
    containers = {"core-mod": ["com.demo.store", "com.demo.queue"], "iface-mod": ["com.demo.api"]}
    try:
        out = s7_enforce_scala.run_scala(repo, con, payload, "active", containers)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["violations"] == 2  # queue→api 直连 + store 经 queue 传递
    rows = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT file_path, payload_json FROM findings ORDER BY rowid"
    ).fetchall()
    by_importer = {json.loads(r[1])["importer"]: json.loads(r[1]) for r in rows}
    assert by_importer["com.demo.queue"]["chain"] == ["com.demo.queue", "com.demo.api"]
    assert by_importer["com.demo.store"]["chain"] == ["com.demo.store", "com.demo.queue", "com.demo.api"]
    assert by_importer["com.demo.store"]["line"] == 3  # 锚定链尾直接 import 边：Queue.scala 第 3 行
    assert all(r[0] == "src/main/scala/com/demo/queue/Queue.scala" for r in rows)


def test_run_scala_idempotent(tmp_path):
    repo = _mk_scala_repo(tmp_path)
    con = _con(repo)
    try:
        first = s7_enforce_scala.run_scala(repo, con, json.loads(SCALA_STRUCTURE), "active", SCALA_CONTAINERS)
        second = s7_enforce_scala.run_scala(repo, con, json.loads(SCALA_STRUCTURE), "active", SCALA_CONTAINERS)
    finally:
        con.close()
    assert first["findings_written"] == second["findings_written"] == 1
    count = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
    ).fetchone()[0]
    assert count == 1  # replace-all 不膨胀


def test_run_scala_compliant_clears_old_findings(tmp_path):
    repo = _mk_scala_repo(tmp_path)
    con = _con(repo)
    con.execute(
        "INSERT INTO findings (pathology, kind, source, anchor_fid, payload_json)"
        " VALUES ('P9', 'layer-violation', 's7-enforce', 'f1', '{}')"
    )
    con.commit()
    con.close()
    # 修掉违例 import
    (repo / "src" / "main" / "scala" / "com" / "demo" / "store" / "Storage.scala").write_text(
        "package com.demo.store\n\nclass Storage {\n    def get(): String = \"s\"\n}\n",
        encoding="utf-8",
    )
    con = _con(repo)
    try:
        out = s7_enforce_scala.run_scala(repo, con, json.loads(SCALA_STRUCTURE), "active", SCALA_CONTAINERS)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["violations"] == 0
    count = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
    ).fetchone()[0]
    assert count == 0  # 合规重跑清旧违例


def test_run_scala_no_packages(tmp_path):
    repo = _mk_scala_repo(tmp_path)
    shutil.rmtree(repo / "src")
    con = _con(repo)
    try:
        out = s7_enforce_scala.run_scala(repo, con, json.loads(SCALA_STRUCTURE), "active", SCALA_CONTAINERS)
    finally:
        con.close()
    assert out["status"] == "not-enforceable"
    assert "no scala packages" in out["reason"]


def test_run_scala_scan_timeout_keeps_findings(tmp_path, monkeypatch):
    repo = _mk_scala_repo(tmp_path)
    con = _con(repo)
    con.execute(
        "INSERT INTO findings (pathology, kind, source, anchor_fid, payload_json)"
        " VALUES ('P9', 'layer-violation', 's7-enforce', 'f1', '{}')"
    )
    con.commit()
    con.close()
    monkeypatch.setattr(
        s7_enforce_scala,
        "scan_scala",
        lambda repo, timeout=600: ({}, [], 0, 0, True),
    )
    con = _con(repo)
    try:
        out = s7_enforce_scala.run_scala(repo, con, json.loads(SCALA_STRUCTURE), "active", SCALA_CONTAINERS, timeout=9)
    finally:
        con.close()
    assert out["status"] == "enforcer-failed"
    assert "scala scan exceeded" in out["reason"]
    count = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
    ).fetchone()[0]
    assert count == 1  # 失败不误删


def test_run_scala_test_root_excluded_e2e(tmp_path):
    """src/test/scala 测试文件的 import 不产违例（java /test/java/、kt /test/kotlin/ 对齐）。"""
    repo = _mk_scala_repo(tmp_path)
    test = repo / "src" / "test" / "scala" / "com" / "demo" / "store"
    test.mkdir(parents=True)
    # 测试里 import api（同生产违例方向）——若泄漏会双计违例
    (test / "StorageSpec.scala").write_text(
        "package com.demo.store\n\n"
        "import com.demo.api.Handler\n\n"
        "class StorageSpec {\n"
        "    def t(): Unit = new Handler()\n"
        "}\n",
        encoding="utf-8",
    )
    con = _con(repo)
    try:
        out = s7_enforce_scala.run_scala(repo, con, json.loads(SCALA_STRUCTURE), "active", SCALA_CONTAINERS)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["violations"] == 1  # 仅 Storage.scala 的生产 import
    assert out["tests_excluded"] == 1
    assert out["files"] == 3  # 测试文件扫描计数诚实


# ------------------------------------------------------ run() 路由


def test_run_routes_scala(tmp_path):
    """纯 Scala 结构 → run() 路由至 scala 引擎并落 P9。"""
    repo = _mk_scala_repo(tmp_path)
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["engine"] == "scala-package-parser"
    assert out["violations"] == 1
    assert out["findings_written"] == 1
    assert out["anchored"] == 1


def test_run_routes_scala_orphan_surfaced(tmp_path):
    repo = _mk_scala_repo(tmp_path)
    (repo / "src" / "main" / "scala" / "com" / "demo" / "loose.scala").write_text(
        "class Loose {}\n", encoding="utf-8"  # 无 package：orphan
    )
    con = _con(repo)
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f3', 'p', 'demo.Loose', 'Class', 'Loose', 'src/main/scala/com/demo/loose.scala', 1, 1, 'h')"
    )
    con.execute("UPDATE structure SET payload_json = ?", (json.dumps({
        "modules": [
            {"module_id": "core-mod", "name": "存储", "responsibility": "存", "symbol_fids": ["f1", "f3"], "layer": "core"},
            {"module_id": "iface-mod", "name": "接口", "responsibility": "面", "symbol_fids": ["f2"], "layer": "interface"},
        ],
        "layers": [
            {"name": "core", "may_depend_on": []},
            {"name": "interface", "may_depend_on": ["core"]},
        ],
    }, ensure_ascii=False),))
    con.commit()
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["violations"] == 1
    assert out["orphan_scala_files"] == 1  # 无 package 声明诚实上报


def test_run_mixed_scala_and_py_divide_and_conquer(tmp_path):
    """混仓分治（C7）：py + scala 双语言并跑——scala 违例如期落库，py 侧（无真实\n    .py 文件）无契约可派生诚实 not-enforceable，整体 partial；分治单次清场清\n    陈旧 findings（写面互斥回归核心件）。"""
    repo = _mk_scala_repo(tmp_path)
    con = _con(repo)
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f3', 'p', 'pyhelper.h', 'Function', 'h', 'pyhelper/mod.py', 1, 2, 'h')"
    )
    con.execute("UPDATE structure SET payload_json = ?", (json.dumps({
        "modules": [
            {"module_id": "core-mod", "name": "存储", "responsibility": "存", "symbol_fids": ["f1"], "layer": "core"},
            {"module_id": "iface-mod", "name": "接口", "responsibility": "面", "symbol_fids": ["f2"], "layer": "interface"},
            {"module_id": "py-mod", "name": "杂", "responsibility": "混", "symbol_fids": ["f3"], "layer": "core"},
        ],
        "layers": [
            {"name": "core", "may_depend_on": []},
            {"name": "interface", "may_depend_on": ["core"]},
        ],
    }, ensure_ascii=False),))
    con.commit()
    con.execute(  # 陈旧 findings 先行：分治单次清场锚
        "INSERT INTO findings (pathology, kind, source, payload_json)"
        " VALUES ('P9', 'layer-violation', 's7-enforce', '\"stale\"')"
    )
    con.commit()
    try:
        out = s7_enforce.run(repo, con)
        stale = con.execute(
            "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
            " AND payload_json = '\"stale\"'"
        ).fetchone()[0]
        total = con.execute(
            "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
        ).fetchone()[0]
    finally:
        con.close()
    assert out["status"] == "partial"
    assert set(out["languages"]) == {"py", "scala"}
    assert out["languages"]["py"]["status"] == "not-enforceable"
    assert out["languages"]["scala"]["status"] == "ok"
    assert out["languages"]["scala"]["contracts"] == 1
    assert out["languages"]["scala"]["violations"] == 1
    assert out["languages"]["scala"]["findings_written"] == 1
    assert out["cross_language_edges"] == []
    assert out["cross_language_edge_groups_total"] == 0
    assert stale == 0  # 分治单次清场：陈旧 findings 已清
    assert total == 1  # 只剩本 run 新写（单语言引擎不清他语言 findings）
def test_run_scala_derive_timeout(tmp_path, monkeypatch):
    repo = _mk_scala_repo(tmp_path)
    monkeypatch.setattr(
        s7_enforce_scala,
        "scan_scala",
        lambda repo, timeout=600: ({}, [], 0, 0, True),
    )
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "enforcer-failed"
    assert "scala scan exceeded" in out["reason"]


def test_cli_enforce_scala_wiring(tmp_path, capsys):
    repo = _mk_scala_repo(tmp_path)
    rc = cli.main(["enforce", str(repo), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["engine"] == "scala-package-parser"
    assert out["findings_written"] == 1
    assert out["anchored"] == 1



# ------------------------------------------------------------------ #317 读面与确定性


def test_scan_scala_read_failure_raises(tmp_path, monkeypatch):
    """#317 探针 A1：读失败不再静默吞成空文本——scan_scala raise
    _FileReadError（package/import 静默丢失是部分图不可信，须拒绝执法）。"""
    repo = _mk_scala_repo(tmp_path)
    real_read_text = Path.read_text

    def locked_read_text(self, *args, **kwargs):
        if self.name == "Storage.scala":
            raise PermissionError(13, "file locked by another process")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked_read_text)
    try:
        s7_enforce_scala.scan_scala(repo)
        raise AssertionError("预期 scan_scala raise _FileReadError")
    except s7_enforce_scala._FileReadError as e:
        assert str(e).startswith("src/main/scala/com/demo/store/Storage.scala: ")


def test_derive_scala_containers_read_failure(tmp_path, monkeypatch):
    """#317 四件套 derive 面：scan 读失败→read_failed 诚实标记+containers={}
    +scala_files 保 DB 真值（防 has["scala"]=False 静默跳过整语言）；
    读失败不入 orphan_files（orphan 伪装——读失败≠无 package 声明）。"""
    repo = _mk_scala_repo(tmp_path)
    real_read_text = Path.read_text

    def locked_read_text(self, *args, **kwargs):
        if self.name == "Storage.scala":
            raise PermissionError(13, "file locked by another process")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked_read_text)
    con = _con(repo)
    try:
        out = s7_enforce_scala.derive_scala_containers(
            repo, con, json.loads(SCALA_STRUCTURE)
        )
    finally:
        con.close()
    assert out["read_failed"].startswith("src/main/scala/com/demo/store/Storage.scala: ")
    assert out["containers"] == {}
    assert out["scala_files"] == 2  # DB 真值保真
    assert "orphan_files" not in out  # 读失败不伪装 orphan 计数


def test_run_scala_read_failure_rejects(tmp_path, monkeypatch):
    """#317：边来源文件（含违例 import com.demo.api.Handler）读失败 →
    run_scala enforcer-failed 拒写 findings（修复前探针坐实 ok/0/0 假阴）。"""
    repo = _mk_scala_repo(tmp_path)
    real_read_text = Path.read_text

    def locked_read_text(self, *args, **kwargs):
        if self.name == "Storage.scala":
            raise PermissionError(13, "file locked by another process")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked_read_text)
    con = _con(repo)
    try:
        out = s7_enforce_scala.run_scala(
            repo, con, json.loads(SCALA_STRUCTURE), "active", SCALA_CONTAINERS
        )
    finally:
        con.close()
    assert out["status"] == "enforcer-failed"
    assert "file read failed" in out["reason"]
    assert "src/main/scala/com/demo/store/Storage.scala" in out["reason"]
    count = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
    ).fetchone()[0]
    assert count == 0  # 拒绝执法不写


def test_run_scala_target_read_failure_rejects(tmp_path, monkeypatch):
    """#317 探针 A3：目标定义文件（package com.demo.api 声明、无 import）读
    失败亦 enforcer-failed——目标面形态：包不入 packages 集→_resolve_import
    最长前缀不命中→import 边判外部丢（假阴）；同族统一裁决"部分扫描不可信"。"""
    repo = _mk_scala_repo(tmp_path)
    real_read_text = Path.read_text

    def locked_read_text(self, *args, **kwargs):
        if self.name == "Handler.scala":
            raise PermissionError(13, "file locked by another process")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked_read_text)
    con = _con(repo)
    try:
        out = s7_enforce_scala.run_scala(
            repo, con, json.loads(SCALA_STRUCTURE), "active", SCALA_CONTAINERS
        )
    finally:
        con.close()
    assert out["status"] == "enforcer-failed"
    assert "src/main/scala/com/demo/api/Handler.scala" in out["reason"]


def test_build_scala_graph_deterministic_key_order():
    """#317 探针 B 坐实钉：graph 键序曾是 set(file_pkg.values()) 迭代序
    （PYTHONHASHSEED 函数，三 seed 三序探针坐实）——修复=sorted(packages)；
    钉防回归。"""
    pkgs = [f"com.p.m{i:02d}" for i in range(10)] + ["com.p.sink"]
    file_pkg = {f"src/{i}/F{i}.scala": p for i, p in enumerate(pkgs)}
    import_rows = [
        {"file": f"src/{i}/F{i}.scala", "line": 2, "target": "com.p.sink.S"}
        for i in range(len(pkgs) - 1)
    ]
    graph, edges = s7_enforce_scala.build_scala_graph(file_pkg, import_rows)
    assert list(graph) == sorted(pkgs)
    assert len(edges) == 10
    contract = {
        "name": "C",
        "source_layer": "L1",
        "forbidden_layer": "L2",
        "source_modules": pkgs[:-1],
        "forbidden_modules": ["com.p.sink"],
    }
    violations = s7_enforce_scala._find_violations(graph, [contract])
    assert [v["importer"] for v in violations] == sorted(pkgs[:-1])

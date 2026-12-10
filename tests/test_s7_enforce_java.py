"""S7 Java 执法引擎单元 + 内置解析器 E2E（真仓 dogfood 见 work/java-enforce-probe）。

引擎无外部执法器（内置源级 package/import 解析器），quick 层直接跑真解析——
mock 只用于超时分支。
"""

import json
import shutil
import sqlite3
from pathlib import Path

from vrp import cli, s7_enforce, s7_enforce_java

SCHEMA = Path(__file__).parent.parent / "vrp" / "schema" / "facts_schema.sql"

JAVA_CONTAINERS = {"core-mod": ["com.demo.store"], "iface-mod": ["com.demo.api"]}

# 两层：core(com.demo.store) ← interface(com.demo.api)；违例 = store 上向 import api
JAVA_STRUCTURE = json.dumps(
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


def _mk_java_repo(tmp_path: Path, structure: str | None = JAVA_STRUCTURE) -> Path:
    repo = tmp_path / "jrepo"
    (repo / ".vrp").mkdir(parents=True)
    con = sqlite3.connect(repo / ".vrp" / "facts.db")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f1', 'p', 'demo.store.Store', 'Class', 'Store', 'src/main/java/com/demo/store/Store.java', 5, 7, 'h')"
    )
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f2', 'p', 'demo.api.Handler', 'Class', 'Handler', 'src/main/java/com/demo/api/Handler.java', 3, 5, 'h')"
    )
    con.execute("INSERT INTO meta (key, value) VALUES ('git_head', '')")
    if structure is not None:
        con.execute(
            "INSERT INTO structure (payload_json, status, created_at) VALUES (?, 'active', 't')",
            (structure,),
        )
    con.commit()
    con.close()
    base = repo / "src" / "main" / "java" / "com" / "demo"
    (base / "store").mkdir(parents=True)
    (base / "api").mkdir(parents=True)
    (base / "api" / "Handler.java").write_text(
        "package com.demo.api;\n\npublic class Handler {\n    public String handle() { return \"h\"; }\n}\n",
        encoding="utf-8",
    )
    # 违例：第 3 行 import com.demo.api（import 行号锚定目标）
    (base / "store" / "Store.java").write_text(
        "package com.demo.store;\n\n"
        "import com.demo.api.Handler;\n\n"
        "public class Store {\n"
        "    public String get() { return new Handler().handle(); }\n"
        "}\n",
        encoding="utf-8",
    )
    return repo


def _con(repo: Path) -> sqlite3.Connection:
    return sqlite3.connect(repo / ".vrp" / "facts.db")


# ------------------------------------------------------------------ unit


def test_blank_noncode():
    src = (
        "int a = 1; // line\n"
        'String b = "x/*y*/z"; /* block */ int c = 3;\n'
        'String t = """\ntext block "q" /* no */\n""";\n'
        "char ch = '\\n'; char dq = '\"';\n"
    )
    out = s7_enforce_java._blank_noncode(src)
    assert out.splitlines()[0].startswith("int a = 1;")  # 行注释空白化保行号
    assert '"x/*y*/z"' not in out  # 字符串整体空白化
    assert "text block" not in out  # 文本块空白化（换行保留）
    assert "block" not in out  # 块注释空白化
    assert "int c = 3;" in out  # 注释后代码保留
    assert "'\\n'" not in out and "'\"'" not in out  # 字符字面量空白化


def test_blank_noncode_unclosed_char_literal_advances():
    """非闭合字符字面量（WIP 文件）不卡死扫描——回退前进（c/rs 同守卫）。"""
    src = "char broken = 'x; int next = 1;\n"
    out = s7_enforce_java._blank_noncode(src)
    assert "int next = 1;" in out


def test_blank_noncode_textblock_escaped_triple_quote():
    """文本块内单引号转义技巧（JLS 3.10.6：转义一个引号即可产出裸三引号且
    不闭合块——javac/jshell 21 探针实证）——转义感知扫描防提前闭合：
    块内 import 文本不泄漏成幻影边（假阳），块后代码不吞。"""
    src = (
        "package a.app;\n"
        "\n"
        "public class App {\n"
        '    static final String SAMPLE = """\n'
        "        plain\n"
        '        \\"""\n'
        "        import a.forbidden.Thing;\n"
        '        """;\n'
        "}\n"
    )
    out = s7_enforce_java._blank_noncode(src)
    assert "import a.forbidden.Thing" not in out  # 块内幻影不泄漏
    assert s7_enforce_java._iter_imports(out) == []
    assert out.splitlines()[0] == "package a.app;"  # 块后代码与行号保持


def test_blank_noncode_unclosed_string_line_truncated():
    """未闭合串（WIP）行尾截断（JLS 3.10.5 串内禁换行，javac 探针：编译错）——
    不吞下一行代码（kt/cs 同家族修，防假阴）。"""
    src = (
        "package a.app;\n"
        "public class App {\n"
        '    String broken = "oops\n'
        "import a.helper.Help;\n"
        "}\n"
    )
    rows = s7_enforce_java._iter_imports(s7_enforce_java._blank_noncode(src))
    assert rows == [("a.helper.Help", 4)]


def test_blank_noncode_four_quotes_not_text_block():
    """4 连引号非文本块起始（javac 探针：开符后缺行终止符即编译错）——
    走串分支优雅降级为两个空串，不把后续代码空白化到 EOF（防假阴）。"""
    src = (
        "package a.app;\n"
        "public class App {\n"
        '    String s = """";\n'
        "}\n"
        "import a.helper.Help;\n"
    )
    rows = s7_enforce_java._iter_imports(s7_enforce_java._blank_noncode(src))
    assert rows == [("a.helper.Help", 5)]


def test_parse_package_and_imports():
    blanked = s7_enforce_java._blank_noncode(
        "package com.demo.store;\n"
        "// import com.fake.One;\n"
        "/* import com.fake.Two; */\n"
        'String s = "import com.fake.Three;";\n'
        "import java.util.List;\n"  # 外部：仍解析（解析阶段决定内外）
        "import com.demo.api.Handler;\n"
        "import static com.demo.util.Log.log;\n"
        "import com.demo.api.*;\n"
    )
    assert s7_enforce_java._parse_package(blanked) == "com.demo.store"
    rows = s7_enforce_java._iter_imports(blanked)
    assert rows == [
        ("java.util.List", 5),
        ("com.demo.api.Handler", 6),
        ("com.demo.util.Log.log", 7),
        ("com.demo.api", 8),
    ]  # 伪 import（注释/字符串）不出现；static/通配剥壳


def test_parse_freeform_package_and_imports():
    """Java 自由格式：token 间任意空白（含换行）合法（javac 21 探针实证，
    与 Kotlin 普通串禁跨行相反）——package/import 段间点号两侧换行宽容，
    捕获组去空白（_clean_name）。"""
    blanked = s7_enforce_java._blank_noncode(
        "package com.\ndemo.\nstore;\n"
        "import com.\ndemo.\napi.Handler;\n"
        "import\nstatic com.demo.util.Log.log;\n"
        "import com.demo.api.\n*;\n"
    )
    assert s7_enforce_java._parse_package(blanked) == "com.demo.store"
    assert s7_enforce_java._iter_imports(blanked) == [
        ("com.demo.api.Handler", 4),
        ("com.demo.util.Log.log", 7),
        ("com.demo.api", 9),
    ]


def test_resolve_import_longest_prefix():
    packages = {"com.demo", "com.demo.api", "com.demo.store", "com.other"}
    assert s7_enforce_java._resolve_import("com.demo.api.Handler", packages) == "com.demo.api"
    assert s7_enforce_java._resolve_import("com.demo.api.Nested.Inner", packages) == "com.demo.api"
    assert s7_enforce_java._resolve_import("com.demo.util.Log.log", packages) == "com.demo"  # 静态导入两段剥
    assert s7_enforce_java._resolve_import("com.demo.api", packages) == "com.demo.api"
    assert s7_enforce_java._resolve_import("java.util.List", packages) is None  # 外部
    assert s7_enforce_java._resolve_import("com.external.Foo", packages) is None


def test_scan_java_packages_tests_and_skip_dirs(tmp_path):
    repo = tmp_path / "proj"
    main = repo / "src" / "main" / "java" / "com" / "x"
    test = repo / "src" / "test" / "java" / "com" / "x"
    gen = repo / "target" / "generated-sources" / "com" / "x"
    (main / "store").mkdir(parents=True)
    (test / "store").mkdir(parents=True)
    (gen).mkdir(parents=True)
    (main / "store" / "Store.java").write_text(
        "package com.x.store;\nimport com.x.api.Api;\n", encoding="utf-8"
    )
    (main / "api").mkdir()
    (main / "api" / "Api.java").write_text("package com.x.api;\n", encoding="utf-8")
    # 测试源根：包入图但不计 import
    (test / "store" / "StoreTest.java").write_text(
        "package com.x.store;\nimport com.x.hidden.Forbidden;\n", encoding="utf-8"
    )
    # target 产物：整体跳过
    (gen / "Gen.java").write_text("package com.x.gen;\n", encoding="utf-8")
    file_pkg, import_rows, files, tests_excluded, timed_out = s7_enforce_java.scan_java(repo)
    assert timed_out is False
    assert file_pkg == {
        "src/main/java/com/x/store/Store.java": "com.x.store",
        "src/main/java/com/x/api/Api.java": "com.x.api",
        "src/test/java/com/x/store/StoreTest.java": "com.x.store",
    }  # target 跳过；测试文件包仍入表（叶包可见）
    assert tests_excluded == 1
    assert files == 3
    assert [r["target"] for r in import_rows] == ["com.x.api.Api"]  # 测试 import 不入列
    graph, edges = s7_enforce_java.build_java_graph(file_pkg, import_rows)
    assert graph == {"com.x.store": ["com.x.api"], "com.x.api": []}
    assert edges == [
        {"file": "src/main/java/com/x/store/Store.java", "line": 2, "src": "com.x.store", "dst": "com.x.api"}
    ]


def test_scan_java_lexer_hardening_e2e(tmp_path):
    """批 39 修法 E2E（javac 21 探针定性，源均可编译）：自由格式 package/import
    段间换行宽容产真边；文本块内转义引号技巧后的 import 文本不泄漏成幻影边。"""
    repo = tmp_path / "proj"
    main = repo / "src" / "main" / "java" / "com" / "x"
    (main / "store").mkdir(parents=True)
    (main / "api").mkdir(parents=True)
    (main / "store" / "Store.java").write_text(
        "package com.x.\nstore;\n\n"
        "import com.x.\napi.Api;\n\n"
        "public class Store {\n"
        '    static final String S = """\n'
        "        import com.x.hidden.Phantom;\n"
        '        \\"""\n'
        '        """;\n'
        "}\n",
        encoding="utf-8",
    )
    (main / "api" / "Api.java").write_text(
        "package com.x.api;\n\npublic class Api {}\n", encoding="utf-8"
    )
    file_pkg, import_rows, _files, _tests_excluded, timed_out = s7_enforce_java.scan_java(repo)
    assert timed_out is False
    assert file_pkg == {
        "src/main/java/com/x/store/Store.java": "com.x.store",
        "src/main/java/com/x/api/Api.java": "com.x.api",
    }
    assert [r["target"] for r in import_rows] == ["com.x.api.Api"]  # 幻影 target 不入列
    graph, edges = s7_enforce_java.build_java_graph(file_pkg, import_rows)
    assert graph == {"com.x.store": ["com.x.api"], "com.x.api": []}
    assert edges == [
        {"file": "src/main/java/com/x/store/Store.java", "line": 4, "src": "com.x.store", "dst": "com.x.api"}
    ]


def test_scan_java_no_package_orphan(tmp_path):
    repo = tmp_path / "proj"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "Default.java").write_text(
        "public class Default {}\n", encoding="utf-8"  # 无 package 声明（默认包）
    )
    file_pkg, import_rows, files, _tests_excluded, _timed_out = s7_enforce_java.scan_java(repo)
    assert file_pkg == {}
    assert import_rows == []
    assert files == 1  # 扫描计数仍诚实


def test_scan_java_timeout(tmp_path):
    repo = _mk_java_repo(tmp_path)
    _file_pkg, _import_rows, _files, _tests, timed_out = s7_enforce_java.scan_java(repo, timeout=0)
    assert timed_out is True


def test_build_java_graph_self_and_external_skipped():
    file_pkg = {
        "a/A.java": "com.a",
        "b/B.java": "com.b",
    }
    import_rows = [
        {"file": "a/A.java", "line": 1, "target": "com.a.Same"},  # 同包：无自环
        {"file": "a/A.java", "line": 2, "target": "com.b.B"},
        {"file": "a/A.java", "line": 3, "target": "java.util.List"},  # 外部：跳过
        {"file": "missing/C.java", "line": 1, "target": "com.b.B"},  # orphan 文件：跳过
    ]
    graph, edges = s7_enforce_java.build_java_graph(file_pkg, import_rows)
    assert graph == {"com.a": ["com.b"], "com.b": []}  # 叶包入图
    assert edges == [{"file": "a/A.java", "line": 2, "src": "com.a", "dst": "com.b"}]


def test_belongs_parent_package_container():
    assert s7_enforce_java._belongs("com.probe.store", ["com.probe"])
    assert s7_enforce_java._belongs("com.probe", ["com.probe"])
    assert not s7_enforce_java._belongs("com.probex", ["com.probe"])  # 前缀污染
    assert not s7_enforce_java._belongs("com.other", ["com.probe"])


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
    violations = s7_enforce_java._find_violations(graph, contracts)
    assert len(violations) == 1
    v = violations[0]
    assert v["importer"] == "a.x" and v["imported"] == "c.x"
    assert v["chain"] == ["a.x", "b.x", "c.x"]  # BFS 最短链


def test_find_violations_forbidden_leaf_visible():
    """forbidden 叶包（无出边）必须在图可见——漏叶即假阴。"""
    graph = {"a.x": ["leaf.x"], "leaf.x": []}
    contracts = [{"name": "n", "source_modules": ["a.x"], "forbidden_modules": ["leaf.x"]}]
    violations = s7_enforce_java._find_violations(graph, contracts)
    assert len(violations) == 1
    assert violations[0]["chain"] == ["a.x", "leaf.x"]


def test_find_violations_none_when_unreachable():
    graph = {"a.x": ["b.x"], "b.x": [], "c.x": []}
    contracts = [{"name": "n", "source_modules": ["a.x"], "forbidden_modules": ["c.x"]}]
    assert s7_enforce_java._find_violations(graph, contracts) == []


def test_derive_java_containers(tmp_path):
    repo = _mk_java_repo(tmp_path)
    con = _con(repo)
    try:
        derived = s7_enforce_java.derive_java_containers(repo, con, json.loads(JAVA_STRUCTURE))
    finally:
        con.close()
    assert derived["containers"] == JAVA_CONTAINERS
    assert derived["java_files"] == 2
    assert derived["orphan_files"] == 0
    assert derived["timed_out"] is False
    assert derived["extensions"] == []


def test_derive_java_containers_orphans_counted(tmp_path):
    repo = _mk_java_repo(tmp_path)
    (repo / "src" / "main" / "java" / "com" / "demo" / "loose.java").write_text(
        "public class Loose {}\n", encoding="utf-8"  # 无 package：orphan
    )
    con = _con(repo)
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f3', 'p', 'demo.Loose', 'Class', 'Loose', 'src/main/java/com/demo/loose.java', 1, 1, 'h')"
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
        derived = s7_enforce_java.derive_java_containers(repo, con, json.loads(con.execute("SELECT payload_json FROM structure").fetchone()[0]))
    finally:
        con.close()
    assert derived["containers"] == JAVA_CONTAINERS  # orphan 不进容器
    assert derived["java_files"] == 3
    assert derived["orphan_files"] == 1  # 无 package 声明诚实计数


# ------------------------------------------------- run_java / run() E2E


def test_run_java_violation_e2e(tmp_path):
    repo = _mk_java_repo(tmp_path)
    con = _con(repo)
    try:
        out = s7_enforce_java.run_java(repo, con, json.loads(JAVA_STRUCTURE), "active", JAVA_CONTAINERS)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["engine"] == "java-import-parser"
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
    assert row[3] == "f1"  # Store.java 首符号
    assert row[4] == "src/main/java/com/demo/store/Store.java"
    assert row[5] == 3 and row[6] == 3  # 违例 import 行
    payload = json.loads(row[7])
    assert payload["source_layer"] == "core"
    assert payload["forbidden_layer"] == "interface"
    assert payload["importer"] == "com.demo.store"
    assert payload["imported"] == "com.demo.api"
    assert payload["chain"] == ["com.demo.store", "com.demo.api"]
    assert payload["line"] == 3


def test_run_java_transitive_e2e(tmp_path):
    """store → queue → api：core 层内传递链触达 interface（import-linter forbidden 同义）。"""
    repo = _mk_java_repo(tmp_path)
    base = repo / "src" / "main" / "java" / "com" / "demo"
    (base / "queue").mkdir()
    (base / "queue" / "Queue.java").write_text(
        "package com.demo.queue;\n\n"
        "import com.demo.api.Handler;\n\n"
        "public class Queue {\n"
        "    public String work() { return new Handler().handle(); }\n"
        "}\n",
        encoding="utf-8",
    )
    (base / "store" / "Store.java").write_text(
        "package com.demo.store;\n\n"
        "import com.demo.queue.Queue;\n\n"
        "public class Store {\n"
        "    public String get() { return new Queue().work(); }\n"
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
        out = s7_enforce_java.run_java(repo, con, payload, "active", containers)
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
    assert by_importer["com.demo.store"]["line"] == 3  # 锚定链尾直接 import 边：Queue.java 第 3 行
    assert all(r[0] == "src/main/java/com/demo/queue/Queue.java" for r in rows)


def test_run_java_idempotent(tmp_path):
    repo = _mk_java_repo(tmp_path)
    con = _con(repo)
    try:
        first = s7_enforce_java.run_java(repo, con, json.loads(JAVA_STRUCTURE), "active", JAVA_CONTAINERS)
        second = s7_enforce_java.run_java(repo, con, json.loads(JAVA_STRUCTURE), "active", JAVA_CONTAINERS)
    finally:
        con.close()
    assert first["findings_written"] == second["findings_written"] == 1
    count = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
    ).fetchone()[0]
    assert count == 1  # replace-all 不膨胀


def test_run_java_compliant_clears_old_findings(tmp_path):
    repo = _mk_java_repo(tmp_path)
    con = _con(repo)
    con.execute(
        "INSERT INTO findings (pathology, kind, source, anchor_fid, payload_json)"
        " VALUES ('P9', 'layer-violation', 's7-enforce', 'f1', '{}')"
    )
    con.commit()
    con.close()
    # 修掉违例 import
    (repo / "src" / "main" / "java" / "com" / "demo" / "store" / "Store.java").write_text(
        "package com.demo.store;\n\npublic class Store {\n    public String get() { return \"s\"; }\n}\n",
        encoding="utf-8",
    )
    con = _con(repo)
    try:
        out = s7_enforce_java.run_java(repo, con, json.loads(JAVA_STRUCTURE), "active", JAVA_CONTAINERS)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["violations"] == 0
    count = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
    ).fetchone()[0]
    assert count == 0  # 合规重跑清旧违例


def test_run_java_no_packages(tmp_path):
    repo = _mk_java_repo(tmp_path)
    shutil.rmtree(repo / "src")
    con = _con(repo)
    try:
        out = s7_enforce_java.run_java(repo, con, json.loads(JAVA_STRUCTURE), "active", JAVA_CONTAINERS)
    finally:
        con.close()
    assert out["status"] == "not-enforceable"
    assert "no java packages" in out["reason"]


def test_run_java_scan_timeout_keeps_findings(tmp_path, monkeypatch):
    repo = _mk_java_repo(tmp_path)
    con = _con(repo)
    con.execute(
        "INSERT INTO findings (pathology, kind, source, anchor_fid, payload_json)"
        " VALUES ('P9', 'layer-violation', 's7-enforce', 'f1', '{}')"
    )
    con.commit()
    con.close()
    monkeypatch.setattr(
        s7_enforce_java,
        "scan_java",
        lambda repo, timeout=600: ({}, [], 0, 0, True),
    )
    con = _con(repo)
    try:
        out = s7_enforce_java.run_java(repo, con, json.loads(JAVA_STRUCTURE), "active", JAVA_CONTAINERS, timeout=9)
    finally:
        con.close()
    assert out["status"] == "enforcer-failed"
    assert "java scan exceeded" in out["reason"]
    count = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
    ).fetchone()[0]
    assert count == 1  # 失败不误删


def test_run_java_test_root_excluded_e2e(tmp_path):
    """src/test/java 测试文件的 import 不产违例（go TestImports / rs cfg(test) 对齐）。"""
    repo = _mk_java_repo(tmp_path)
    test = repo / "src" / "test" / "java" / "com" / "demo" / "store"
    test.mkdir(parents=True)
    # 测试文件 import 违例方向（store→api 已是违例）之外再造 interface→interface 无关；
    # 这里在测试里 import api（同生产违例方向）——若泄漏会双计违例
    (test / "StoreTest.java").write_text(
        "package com.demo.store;\n\n"
        "import com.demo.api.Handler;\n\n"
        "public class StoreTest {\n"
        "    public void t() { new Handler(); }\n"
        "}\n",
        encoding="utf-8",
    )
    con = _con(repo)
    try:
        out = s7_enforce_java.run_java(repo, con, json.loads(JAVA_STRUCTURE), "active", JAVA_CONTAINERS)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["violations"] == 1  # 仅 Store.java 的生产 import
    assert out["tests_excluded"] == 1
    assert out["files"] == 3  # 测试文件扫描计数诚实


# ------------------------------------------------------ run() 路由


def test_run_routes_java(tmp_path):
    """纯 Java 结构 → run() 路由至 java 引擎并落 P9。"""
    repo = _mk_java_repo(tmp_path)
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "ok"
    assert out["engine"] == "java-import-parser"
    assert out["violations"] == 1
    assert out["findings_written"] == 1
    assert out["anchored"] == 1


def test_run_routes_java_orphan_surfaced(tmp_path):
    repo = _mk_java_repo(tmp_path)
    (repo / "src" / "main" / "java" / "com" / "demo" / "loose.java").write_text(
        "public class Loose {}\n", encoding="utf-8"  # 无 package：orphan
    )
    con = _con(repo)
    con.execute(
        "INSERT INTO symbols (fid, project, qualified_name, label, name, file_path, start_line, end_line, content_hash)"
        " VALUES ('f3', 'p', 'demo.Loose', 'Class', 'Loose', 'src/main/java/com/demo/loose.java', 1, 1, 'h')"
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
    assert out["orphan_java_files"] == 1  # 无 package 声明诚实上报


def test_run_mixed_java_and_py_divide_and_conquer(tmp_path):
    """混仓分治（C7）：py + java 双语言并跑——java 违例如期落库，py 侧（无真实\n    .py 文件）无契约可派生诚实 not-enforceable，整体 partial；分治单次清场清\n    陈旧 findings（写面互斥回归核心件）。"""
    repo = _mk_java_repo(tmp_path)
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
    assert set(out["languages"]) == {"py", "java"}
    assert out["languages"]["py"]["status"] == "not-enforceable"
    assert out["languages"]["java"]["status"] == "ok"
    assert out["languages"]["java"]["contracts"] == 1
    assert out["languages"]["java"]["violations"] == 1
    assert out["languages"]["java"]["findings_written"] == 1
    assert out["cross_language_edges"] == []
    assert out["cross_language_edge_groups_total"] == 0
    assert stale == 0  # 分治单次清场：陈旧 findings 已清
    assert total == 1  # 只剩本 run 新写（单语言引擎不清他语言 findings）
def test_run_java_derive_timeout(tmp_path, monkeypatch):
    repo = _mk_java_repo(tmp_path)
    monkeypatch.setattr(
        s7_enforce_java,
        "scan_java",
        lambda repo, timeout=600: ({}, [], 0, 0, True),
    )
    con = _con(repo)
    try:
        out = s7_enforce.run(repo, con)
    finally:
        con.close()
    assert out["status"] == "enforcer-failed"
    assert "java scan exceeded" in out["reason"]


def test_cli_enforce_java_wiring(tmp_path, capsys):
    repo = _mk_java_repo(tmp_path)
    rc = cli.main(["enforce", str(repo), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["engine"] == "java-import-parser"
    assert out["findings_written"] == 1
    assert out["anchored"] == 1



# ------------------------------------------------------------------ #319 读面与确定性


def test_scan_java_read_failure_raises(tmp_path, monkeypatch):
    """#319 探针 A1：读失败不再静默吞成空文本——scan_java raise
    _FileReadError（package/import 静默丢失是部分图不可信，须拒绝执法）。"""
    repo = _mk_java_repo(tmp_path)
    real_read_text = Path.read_text

    def locked_read_text(self, *args, **kwargs):
        if self.name == "Store.java":
            raise PermissionError(13, "file locked by another process")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked_read_text)
    try:
        s7_enforce_java.scan_java(repo)
        raise AssertionError("预期 scan_java raise _FileReadError")
    except s7_enforce_java._FileReadError as e:
        assert str(e).startswith("src/main/java/com/demo/store/Store.java: ")


def test_derive_java_containers_read_failure(tmp_path, monkeypatch):
    """#319 四件套 derive 面：scan 读失败→read_failed 诚实标记+containers={}
    +java_files 保 DB 真值（防 has["java"]=False 静默跳过整语言）；
    读失败不入 orphan_files（orphan 伪装——读失败≠无 package 声明）。"""
    repo = _mk_java_repo(tmp_path)
    real_read_text = Path.read_text

    def locked_read_text(self, *args, **kwargs):
        if self.name == "Store.java":
            raise PermissionError(13, "file locked by another process")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked_read_text)
    con = _con(repo)
    try:
        out = s7_enforce_java.derive_java_containers(
            repo, con, json.loads(JAVA_STRUCTURE)
        )
    finally:
        con.close()
    assert out["read_failed"].startswith("src/main/java/com/demo/store/Store.java: ")
    assert out["containers"] == {}
    assert out["java_files"] == 2  # DB 真值保真
    assert "orphan_files" not in out  # 读失败不伪装 orphan 计数


def test_run_java_read_failure_rejects(tmp_path, monkeypatch):
    """#319：边来源文件（含违例 import com.demo.api.Handler）读失败 →
    run_java enforcer-failed 拒写 findings（修复前探针坐实 ok/0 假阴）。"""
    repo = _mk_java_repo(tmp_path)
    real_read_text = Path.read_text

    def locked_read_text(self, *args, **kwargs):
        if self.name == "Store.java":
            raise PermissionError(13, "file locked by another process")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked_read_text)
    con = _con(repo)
    try:
        out = s7_enforce_java.run_java(
            repo, con, json.loads(JAVA_STRUCTURE), "active", JAVA_CONTAINERS
        )
    finally:
        con.close()
    assert out["status"] == "enforcer-failed"
    assert "file read failed" in out["reason"]
    assert "src/main/java/com/demo/store/Store.java" in out["reason"]
    count = sqlite3.connect(repo / ".vrp" / "facts.db").execute(
        "SELECT COUNT(*) FROM findings WHERE source = 's7-enforce'"
    ).fetchone()[0]
    assert count == 0  # 拒绝执法不写


def test_run_java_target_read_failure_rejects(tmp_path, monkeypatch):
    """#319 探针 A3：目标定义文件（package com.demo.api 声明、无 import）读
    失败亦 enforcer-failed——目标面形态：包不入 packages 集→_resolve_import
    最长前缀不命中→import 边判外部丢（假阴）；同族统一裁决"部分扫描不可信"。"""
    repo = _mk_java_repo(tmp_path)
    real_read_text = Path.read_text

    def locked_read_text(self, *args, **kwargs):
        if self.name == "Handler.java":
            raise PermissionError(13, "file locked by another process")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked_read_text)
    con = _con(repo)
    try:
        out = s7_enforce_java.run_java(
            repo, con, json.loads(JAVA_STRUCTURE), "active", JAVA_CONTAINERS
        )
    finally:
        con.close()
    assert out["status"] == "enforcer-failed"
    assert "src/main/java/com/demo/api/Handler.java" in out["reason"]


def test_build_java_graph_deterministic_key_order():
    """#319 探针 B 坐实钉：graph 键序曾是 set(file_pkg.values()) 迭代序
    （PYTHONHASHSEED 函数，三 seed 三序探针坐实）——修复=sorted(packages)；
    钉防回归。"""
    pkgs = [f"com.p.m{i:02d}" for i in range(10)] + ["com.p.sink"]
    file_pkg = {f"src/{i}/F{i}.java": p for i, p in enumerate(pkgs)}
    import_rows = [
        {"file": f"src/{i}/F{i}.java", "line": 2, "target": "com.p.sink.S"}
        for i in range(len(pkgs) - 1)
    ]
    graph, edges = s7_enforce_java.build_java_graph(file_pkg, import_rows)
    assert list(graph) == sorted(pkgs)
    assert len(edges) == 10
    contract = {
        "name": "C",
        "source_layer": "L1",
        "forbidden_layer": "L2",
        "source_modules": pkgs[:-1],
        "forbidden_modules": ["com.p.sink"],
    }
    violations = s7_enforce_java._find_violations(graph, [contract])
    assert [v["importer"] for v in violations] == sorted(pkgs[:-1])

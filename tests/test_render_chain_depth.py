# -*- coding: utf-8 -*-
"""#331 depth_from_source 单元面：深链 RecursionError 修（Kahn 迭代化）
+DAG 等价+环规范语义 pin。"""
from vrp.render_chain import depth_from_source


def test_depth_deep_chain_5000_no_recursion_error():
    """#331：万级深链（>Python 递归限 1000）不崩——修前朴素递归
    RecursionError（探针坐实 5000 链崩）；Kahn 拓扑迭代化后全量深度正确。"""
    n = 5000
    fids = [f"s{i}" for i in range(n)]
    edges = [(f"s{i}", f"s{i+1}", "CALLS") for i in range(n - 1)]
    depth, indeg = depth_from_source(fids, edges)
    assert depth["s0"] == 0
    assert depth[f"s{n-1}"] == n - 1, "链深全量（截断/崩溃都不可接受）"
    assert indeg["s0"] == 0 and indeg[f"s{n-1}"] == 1


def test_depth_dag_and_cycle_and_selfloop_semantics():
    """#331 pin：DAG 最长路等价+环规范语义（环成员不入队不累计，
    进入点无关——比旧递归版进入点依赖语义更规范）+自环深度 0+列外 indeg 计。"""
    # DAG 分支汇合
    d1, i1 = depth_from_source(
        ["a", "b", "c", "d"],
        [("a", "c", "C"), ("b", "c", "C"), ("c", "d", "C")],
    )
    assert d1 == {"a": 0, "b": 0, "c": 1, "d": 2}
    assert i1 == {"a": 0, "b": 0, "c": 2, "d": 1}
    # 环 a→b→c→a + 跨环入边 d→a
    d2, _ = depth_from_source(
        ["a", "b", "c", "d"],
        [("a", "b", "C"), ("b", "c", "C"), ("c", "a", "C"), ("d", "a", "C")],
    )
    assert d2["d"] == 0
    assert d2["a"] == 1, "跨环入边松弛生效"
    assert d2["b"] == 0 and d2["c"] == 0, "环成员不入队不累计（规范语义）"
    # 自环
    d3, _ = depth_from_source(["x"], [("x", "x", "C")])
    assert d3["x"] == 0
    # 列外 fid（边指向不在 fids 的节点）：深度表只含列内，indeg 仍计
    d4, i4 = depth_from_source(["p", "q"], [("p", "ext", "C"), ("p", "q", "C")])
    assert d4 == {"p": 0, "q": 1}
    assert i4["ext"] == 1, "列外 indeg 计数（旧版行为保持）"

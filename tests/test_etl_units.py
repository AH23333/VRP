import hashlib

from vrp.etl import anchor_qn, cast_fid, _decode_props


def test_cast_fid_stable():
    a = cast_fid("proj", "src.a.foo", "deadbeef")
    b = cast_fid("proj", "src.a.foo", "deadbeef")
    c = cast_fid("proj", "src.a.foo", "other")
    d = cast_fid("other", "src.a.foo", "deadbeef")
    assert a == b
    assert a != c
    assert a != d
    assert len(a) == 64
    int(a, 16)


def test_cast_fid_unicode_safe():
    fid = cast_fid("proj", "src.中文.函数", "")
    assert len(fid) == 64


def test_decode_props():
    assert _decode_props(None) == {}
    assert _decode_props("") == {}
    assert _decode_props('{"strategy":"lsp_direct"}') == {"strategy": "lsp_direct"}
    assert _decode_props("[1,2]") == {}
    assert _decode_props("not json") == {}


def test_anchor_qn_reanchors_cbm_project_prefix():
    """#262：CBM 择名漂移（库文件名/行 project 域变）时 qn 剥 CBM 前缀重锚 ns。"""
    assert anchor_qn("D-x-y-proj.p.a.f", "D-x-y-proj", "proj") == "proj.p.a.f"
    # Project 根节点（qn == project）直接 ns
    assert anchor_qn("D-x-y-proj", "D-x-y-proj", "proj") == "proj"
    # 无 CBM project 前缀的 qn 原样保留（fid 的 project 段仍锚 ns）
    assert anchor_qn("p.a.f", "D-x-y-proj", "proj") == "p.a.f"


def test_anchor_qn_idempotent_when_stem_equals_ns():
    """正常路径（CBM 尊重 --name，stem == ns）：qn 字节不变，增量携带零扰动。"""
    assert anchor_qn("proj.p.a.f", "proj", "proj") == "proj.p.a.f"
    assert anchor_qn("proj", "proj", "proj") == "proj"
    assert anchor_qn("p.a.f", "proj", "proj") == "p.a.f"

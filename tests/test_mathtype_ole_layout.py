"""Equation.DSMT4 OLE 对象的二进制布局回归。

背景：生成对象时若 CompObj / \x01Ole / \x03ObjInfo / Equation Native 头的字节布局
与真实 MathType 不一致，Word 打开含公式的文档会闪退（双击即退，无报错）。

真实样本取自「电工技术学报论文模板.docx」里 43 个 MathType 对象，逐字节核对：
- \x01CompObj 105 字节，首 4 字节 01 00 fe ff，字符串是 ANSI（含结尾 NUL），
  依次为 user type / clipboard format / progID，后跟标记 F4 39 B2 71
- \x01Ole 20 字节：01 00 00 02 08 00 00 00 + 12 个 0
- \x03ObjInfo 6 字节：00 00 03 00 01 00
- Equation Native 28 字节头：cbHdr=28, version=0, cf=2, 保留 2 字节,
  cbObject 在**偏移 8**，值 = MTEF 字节数

这些常量一旦写错，产物在 Word 里不是「显示异常」而是直接崩溃，所以必须锁死。
"""
import io
import struct

import olefile
import pytest


@pytest.fixture()
def ole_bytes():
    from earlyz.mathtype.mtef import Char, Equation, Line
    from earlyz.mathtype.ole import equation_to_ole

    eq = Equation()
    eq.records = [Line(items=[Char(typeface=1, mtcode=ord("x"))])]
    return equation_to_ole(eq)


def test_compobj_matches_realtemplate_layout(ole_bytes):
    ole = olefile.OleFileIO(io.BytesIO(ole_bytes))
    cb = ole.openstream("\x01CompObj").read()
    assert len(cb) == 105, f"CompObj 应为 105 字节，实际 {len(cb)}"
    assert cb[:4] == bytes.fromhex("0100feff"), "版本号字节序错误（曾写成 feff0100）"
    assert b"MathType 6.0 Equation\x00" in cb
    assert b"MathType EF\x00" in cb
    assert b"Equation.DSMT4\x00" in cb
    # 字符串必须是 ANSI 单字节；UTF-16 会让 Word 找不到公式服务器
    assert b"E\x00q\x00u\x00" not in cb
    # 标记在倒数第 16 字节处，后面跟 12 个 0
    assert cb[-16:-12] == bytes.fromhex("f439b271")


def test_ole_and_objinfo_streams(ole_bytes):
    ole = olefile.OleFileIO(io.BytesIO(ole_bytes))
    assert ole.openstream("\x01Ole").read() == bytes.fromhex(
        "0100000208000000") + b"\x00" * 12
    assert ole.openstream("\x03ObjInfo").read() == bytes.fromhex("000003000100")


def test_equation_native_header_layout(ole_bytes):
    ole = olefile.OleFileIO(io.BytesIO(ole_bytes))
    native = ole.openstream("Equation Native").read()
    assert len(native) > 28
    assert struct.unpack("<H", native[0:2])[0] == 28      # cbHdr
    assert struct.unpack("<H", native[2:4])[0] == 0       # version
    assert struct.unpack("<H", native[4:6])[0] == 2       # cf
    cbp = struct.unpack("<I", native[8:12])[0]            # cbObject 在偏移 8
    assert cbp == len(native) - 28, (
        f"cbObject 应等于 MTEF 长度 {len(native) - 28}，读到 {cbp}；"
        "偏移写错会让 Word 按错误长度解析而崩溃"
    )
    # MTEF v5 起始字节
    assert native[28] == 5

"""mathtype 包单测：from_latex, render, ole 的集成测试。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from earlyz.mathtype.from_latex import latex_to_mtef, LatexParseError
from earlyz.mathtype.render import equation_to_wmf
from earlyz.mathtype.ole import equation_to_ole
from earlyz.mathtype.mtef import write_equation, read_equation
from earlyz.mathtype.cfb import read_streams


def test_latex_simple_frac():
    """简单分数：\\frac{a}{b}"""
    eq = latex_to_mtef(r'\frac{a}{b}')
    assert eq.version == 5
    body = eq.body()
    assert body is not None
    # 验证能序列化
    bin_data = write_equation(eq)
    assert len(bin_data) > 10
    # 验证能反序列化
    eq2 = read_equation(bin_data)
    assert write_equation(eq2) == bin_data


def test_latex_sqrt():
    """根号：\\sqrt{x}"""
    eq = latex_to_mtef(r'\sqrt{x}')
    body = eq.body()
    assert body is not None


def test_latex_superscript():
    """上标：x^2"""
    eq = latex_to_mtef(r'x^2')
    body = eq.body()
    assert body is not None


def test_latex_subscript():
    """下标：a_i"""
    eq = latex_to_mtef(r'a_i')
    body = eq.body()
    assert body is not None


def test_latex_subsup():
    """上下标：x_i^2"""
    eq = latex_to_mtef(r'x_i^2')
    body = eq.body()
    assert body is not None


def test_latex_greek():
    """希腊字母：\\alpha + \\beta = \\Gamma"""
    eq = latex_to_mtef(r'\alpha + \beta = \Gamma')
    body = eq.body()
    assert body is not None


def test_latex_sum():
    """求和：\\sum_{i=1}^{n} x_i"""
    eq = latex_to_mtef(r'\sum_{i=1}^{n} x_i')
    body = eq.body()
    assert body is not None


def test_latex_int():
    """积分：\\int_0^1 f(x) dx"""
    eq = latex_to_mtef(r'\int_0^1 f(x) dx')
    body = eq.body()
    assert body is not None


def test_latex_hat():
    """重音：\\hat{x}"""
    eq = latex_to_mtef(r'\hat{x}')
    body = eq.body()
    assert body is not None


def test_latex_left_right():
    """定界符：\\left( \\frac{a}{b} \\right)"""
    eq = latex_to_mtef(r'\left( \frac{a}{b} \right)')
    body = eq.body()
    assert body is not None


def test_latex_complex():
    """复杂公式：E = mc^2"""
    eq = latex_to_mtef(r'E = mc^2')
    body = eq.body()
    assert body is not None


def test_latex_matrix():
    """矩阵"""
    latex_src = r'\begin{matrix} a & b \\ c & d \end{matrix}'
    eq = latex_to_mtef(latex_src)
    body = eq.body()
    assert body is not None


def test_render_wmf():
    """WMF 渲染：生成的 WMF 必须有 placeable header"""
    eq = latex_to_mtef(r'\frac{a}{b}')
    wmf = equation_to_wmf(eq)
    assert len(wmf) > 22  # 至少有 placeable header
    # 检查 placeable header magic
    assert wmf[:4] == b'\xD7\xCD\xC6\x9A'


def test_ole_roundtrip():
    """OLE 往返：latex → MTEF → OLE → CFB 解包 → MTEF → 逐字节一致"""
    eq = latex_to_mtef(r'x^2 + y^2 = z^2')
    ole_bin = equation_to_ole(eq)
    
    # 解包 CFB
    streams, clsid = read_streams(ole_bin)
    assert clsid == bytes.fromhex("03CE0200 00000000 C0000000 00000046".replace(" ", ""))
    
    # 检查 4 个流都存在
    assert '\x01CompObj' in streams
    assert '\x01Ole' in streams
    assert '\x03ObjInfo' in streams
    assert 'Equation Native' in streams
    
    # 提取 MTEF（跳过 28 字节头）
    native = streams['Equation Native']
    assert len(native) > 28
    mtef_bin = native[28:]
    
    # 反序列化
    eq2 = read_equation(mtef_bin)
    
    # 验证往返一致
    assert write_equation(eq) == write_equation(eq2)


def test_latex_invalid():
    """无效 LaTeX 应该抛出 LatexParseError"""
    try:
        latex_to_mtef(r'\frac{a}')  # 缺少第二个参数
        assert False, "should raise LatexParseError"
    except LatexParseError:
        pass


def test_latex_unsupported_cmd():
    """不支持的命令应该尝试作为函数名"""
    eq = latex_to_mtef(r'\unknown{x}')
    body = eq.body()
    assert body is not None


if __name__ == '__main__':
    import pytest
    pytest.main([__file__, '-v'])

# -*- coding: utf-8 -*-
"""rPr extras 通道的语义边界（2026-09-27 真机事故）。

事故：CJC 模板的 `authors` / `authors_en` 等角色带 `rpr_extra_xml` →
`_apply_extra_xml` 先 `_clear_extra_properties`（"清掉未建模属性再精确回放模板 extras"）
→ **vertAlign（上标/下标）被当未建模 extras 清掉** → 用户论文的作者角标
`1)`/`2)`、参考文献引用上标全部消失（真机：源 9 上标/65 下标 → 产物 1/5）。

边界（本测试锁定）：
  - 模板 extras 通道管**版式**：w / kern / szCs / spacing … → 清掉后按模板回放（不变）；
  - **作者语义**不属于模板：vertAlign（上标下标）、oMath（数学 run 标记）、
    vanish / specVanish（隐藏文本）、rtl（书写方向）→ 既不清、也不由 extras 注入
    （角色级 extras 注入 vertAlign 会把整行都变成上标——那是错的）。
"""
from __future__ import annotations

from lxml import etree as StdET

from earlyz.actions.new_actions import _apply_extra_xml, _clear_extra_properties
from earlyz.ir.ooxml_format import local_name

_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _rpr(xml: str):
    return StdET.fromstring(f"<w:rPr {_NS}>{xml}</w:rPr>")


def test_clear_extra_keeps_authorial_semantics():
    rpr = _rpr('<w:vertAlign w:val="superscript"/><w:oMath/><w:vanish/>'
               '<w:rtl/><w:kern w:val="2"/><w:szCs w:val="21"/><w:w w:val="100"/>')
    _clear_extra_properties(rpr, "rPr")
    names = {local_name(c.tag) for c in rpr}
    # 作者语义必须存活
    assert {"vertAlign", "oMath", "vanish", "rtl"} <= names, names
    # 版式 extras 仍被清（由模板回放决定）
    assert not ({"kern", "szCs", "w"} & names), names


def test_replay_extra_does_not_inject_authorial_semantics():
    """角色级 extras 不得注入 vertAlign——那会把整行都变成上标。"""
    rpr = _rpr('<w:vertAlign w:val="subscript"/>')
    _apply_extra_xml(rpr, f"<w:rPr {_NS}><w:vertAlign w:val=\"superscript\"/><w:kern w:val=\"2\"/></w:rPr>", "rPr")
    vals = [c.get(f"{{http://schemas.openxmlformats.org/wordprocessingml/2006/main}}val")
            for c in rpr if local_name(c.tag) == "vertAlign"]
    assert vals == ["subscript"], vals          # 作者语义原样保留，不被模板覆盖
    assert any(local_name(c.tag) == "kern" for c in rpr)   # 版式 extras 正常回放
    assert sum(1 for c in rpr if local_name(c.tag) == "vertAlign") == 1   # 不重复

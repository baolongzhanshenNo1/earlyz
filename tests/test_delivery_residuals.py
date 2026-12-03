"""封面残留告警：期刊首页的「关键词/摘要」行不能被当成第二个标题。"""
from __future__ import annotations


class _P:
    def __init__(self, text):
        self.text = text


class _IR:
    def __init__(self, texts):
        self.paragraphs = [_P(t) for t in texts]


def _patch_cover_end(monkeypatch):
    import earlyz.spec.decompiler as dec
    monkeypatch.setattr(dec, "find_cover_end", lambda ir: len(ir.paragraphs))


def test_keywords_line_is_not_treated_as_second_title(monkeypatch):
    _patch_cover_end(monkeypatch)
    from earlyz.validation.delivery import _cover_residual_hints
    ir = _IR([
        "面向密集边缘网络的自适应任务卸载方法",
        "关键词移动边缘计算；任务卸载；能效",
        "摘要本文研究密集边缘网络中的自适应任务卸载",
    ])
    assert _cover_residual_hints(ir, spec=None) == []


def test_two_real_titles_still_flagged(monkeypatch):
    _patch_cover_end(monkeypatch)
    from earlyz.validation.delivery import _cover_residual_hints
    ir = _IR([
        "基于深度强化学习的边缘计算任务卸载方法研究",
        "面向密集边缘网络的自适应任务卸载方法设计与实现",
    ])
    assert _cover_residual_hints(ir, spec=None) != []

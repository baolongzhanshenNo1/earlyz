"""react-app UI 不变量钉子（EZI-0078 前端守卫轨）。

react-app 没有 pytest 行为覆盖面——UI 行为靠「重建 + 真机 CDP/vision 验收」兜底
（构建版内嵌 dist，前端改动必须重建才可见）。但 g1.5（摆回即红）需要一个能翻红
的守卫：这里钉的是**已修复缺陷的反向不变量**——任何一条被摆回基线，对应断言
必红。g1 由此拿到真实的子集面，g1.5 由此拿到翻红能力。

维护约定（EZI-0078 起）：每个 react-app issue 交付时，把本批新增的 UI 不变量
钉进本文件；纯重构/无新不变量的前端批次，至少钉一条「本批可见产物」断言
（新组件文件存在 + 关键类名/事件存在），否则 g1.5 摆回后仍全绿（守卫无效）。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "react-app/src/index.css").read_text(encoding="utf-8")
SUB = (ROOT / "react-app/src/views/SubscriptionView.tsx").read_text(encoding="utf-8")
HOOK = (ROOT / "react-app/src/hooks/use-native-dialog.ts").read_text(encoding="utf-8")
SIDEBAR = (ROOT / "react-app/src/app/Sidebar.tsx").read_text(encoding="utf-8")


def test_dialog_closed_state_must_be_explicitly_hidden():
    """点击吞噬事故（2026-11-26）：作者样式 display:flex 恒赢 UA 关态
    display:none（与特异性无关），关着的弹窗 opacity:0 仍在吃点击——
    公告/设置/账号/帮助四个隐形 dialog 曾盖住整个侧栏导航区。"""
    needle = ".settings-dlg:not([open]) { display: none; }"
    assert needle in CSS, "关态显式隐藏被回退：.settings-dlg:not([open]) 必须 display:none（否则隐形弹窗吃点击）"


def test_dialog_family_height_must_be_fit_content():
    """底部留白事故（2026-11-26）：top-layer 的 dialog 是 inset:0 绝对定位盒，
    height:auto 在其中被拉伸到整个视口、再被 max-height 砍 → 内容只有一半、
    底部凭空多出 ~300px 空白。fit-content 才是内容高（UA 自己的口径）。"""
    assert ".hs-dlg { width: min(560px, calc(100vw - 48px)); height: fit-content;" in CSS, \
        "帮助/支持弹窗高度契约被回退（hs-dlg 必须 fit-content）"
    assert SUB.count("height: fit-content") >= 3, \
        "购买流弹窗高度契约被回退（cfm/suc/act/chn 变体必须 fit-content）"
    assert "height: auto; max-height:" not in SUB, \
        "height:auto + inset:0 的错误形态回流了（会被拉伸到满视口）"


def test_purchase_flow_is_native_dialogs():
    """购买流四弹窗必须走原生 <dialog>（.settings-dlg 家族）：motion 壳/overlay
    壳退役后不得回流——回流会带回 display:flex 吃点击与 window 级 ESC 链。"""
    for tid in ("confirm-purchase-dlg", "activate-dlg", "success-dlg", "channels-dlg"):
        assert f'data-testid="{tid}"' in SUB, f"{tid} 不再是原生 dialog（motion/overlay 壳回流）"
    assert 'className="settings-dlg chn-dlg"' in SUB, "渠道弹窗脱settings-dlg家族"


def test_native_dialog_exit_contract_exists():
    """退场契约：data-closing → transitionend/兜底 → close()。钩子与使用方都要有。"""
    assert "data-closing" in HOOK, "useNativeDialog 退场契约丢失"
    assert "data-closing" in SUB, "弹窗使用方未接退场契约（ESC 无动画回归）"


def test_sidebar_geometry_contract():
    """侧栏几何：可拖宽手柄 + 收起态 + localStorage 持久化（2026-11-26 批次）。"""
    assert 'role="separator"' in SIDEBAR, "侧栏拖宽手柄丢失"
    assert "earlyz.sidebar.w" in SIDEBAR and "earlyz.sidebar.collapsed" in SIDEBAR, \
        "侧栏几何持久化键丢失"

"""render_pdf_path 长路径重定向回归（2026-10-08 预览卡死事故）。

真机根因：产物名链式追加「-suggest-时间戳」使 render.pdf 全路径 264 字符越过
MAX_PATH(260)——Word SaveAs2 在超长目标路径上静默卡死（300s 超时→officecli
逐页兜底→「预览一直加载不出来」）。修复：≥250 改写入短临时目录。
"""
from pathlib import Path

from earlyz.validation.renderers import render_pdf_path


def test_short_path_keeps_beside_doc():
    p = Path("C:/x/short.docx")
    got = render_pdf_path(p)
    assert got == Path("C:/x/short.render.pdf")


def test_long_path_redirects_to_short_temp_dir():
    stem = "长" * 220 + "-suggest-20261007-123456"
    long_doc = Path("C:/some/dir/" + stem + ".docx")
    assert len(str(long_doc)) >= 250  # 前提校验：必须真的越过阈值
    got = render_pdf_path(long_doc)
    assert "earlyz-render" in str(got)
    assert len(str(got)) < 200
    assert got.name.endswith(".render.pdf")

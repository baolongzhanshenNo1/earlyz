"""M1 冒烟：验证 Nuitka+MSVC 工具链能把 C 扩展依赖带进 standalone 产物。"""
import docx
import yaml
import lxml.etree
import pypdfium2 as pdfium  # PDFium（2026-09-30 替换 PyMuPDF）
import click

print("SMOKE-OK", pdfium.PDFIUM_INFO)

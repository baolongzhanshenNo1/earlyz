"""EarlyZ_Rename_UI 产物渲染验证：docx → PDF → PNG（LibreOffice），检查页数 + 抽样视觉验证准备
用法: python render_verify.py <docx路径>
"""
import sys, os, subprocess, tempfile
from pathlib import Path

LO = r"D:\LibreOffice\program\soffice.exe"

def render(docx: str) -> dict:
    p = Path(docx)
    if not p.exists():
        return {"error": f"文件不存在: {docx}"}
    outdir = p.parent / f"_render_{p.stem[:20]}"
    outdir.mkdir(exist_ok=True)
    subprocess.run([LO, "--headless", "--convert-to", "pdf", "--outdir", str(outdir), str(p)],
                   capture_output=True, timeout=180)
    pdf = outdir / (p.stem + ".pdf")
    if not pdf.exists():
        return {"error": "PDF 转换失败"}
    # 页数
    import re
    with open(pdf, "rb") as f:
        data = f.read()
    pages = max(len(re.findall(rb"/Type\s*/Page[^s]", data)), 1)
    # PNG（前 3 页）
    pngs = []
    for i in range(1, min(pages, 3) + 1):
        png = outdir / f"page{i}.png"
        subprocess.run([LO, "--headless", "--convert-to", "png", f"--outdir", str(outdir),
                        pdf.as_posix()], capture_output=True, timeout=120)
        cand = outdir / (pdf.stem + ".png")
        if cand.exists():
            pngs.append(str(cand))
    return {"pdf": str(pdf), "pages": pages, "pngs": pngs, "outdir": str(outdir)}

if __name__ == "__main__":
    r = render(sys.argv[1])
    print(json := __import__("json").dumps(r, ensure_ascii=False))

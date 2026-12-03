"""
早睡 (EarlyZ) Pipeline — 统一流水线配置 v3

格式规则从规范模板自动提取（spec_reader）。
用户通过对话覆盖的优先。
"""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import os


def _resolve_libreoffice_path() -> str:
    """解析 LibreOffice 路径，优先级：
    1. Tauri msiexec /a 解压版：%APPDATA%\\早睡 (EarlyZ)\\libreoffice\\LibreOffice\\program\\soffice.exe
    2. Portable 旧版：%APPDATA%\\早睡 (EarlyZ)\\libreoffice\\LibreOfficePortable\\App\\libreoffice\\program\\soffice.exe
    3. 系统安装版：C:\\Program Files\\LibreOffice\\program\\soffice.exe
    """
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        # 新：msiexec /a 解压到此目录
        msi_path = (
            Path(appdata) / "早睡 (EarlyZ)" / "libreoffice"
            / "LibreOffice" / "program" / "soffice.exe"
        )
        if msi_path.exists():
            return str(msi_path)
        # 旧：PortableApps 版
        portable = (
            Path(appdata) / "早睡 (EarlyZ)" / "libreoffice"
            / "LibreOfficePortable" / "App" / "libreoffice"
            / "program" / "soffice.exe"
        )
        if portable.exists():
            return str(portable)

    system_install = Path("C:/Program Files/LibreOffice/program/soffice.exe")
    if system_install.exists():
        return str(system_install)

    if appdata:
        return str(msi_path)
    return "C:/Program Files/LibreOffice/program/soffice.exe"


@dataclass
class PipelineConfig:
    """早睡 (EarlyZ) 格式流水线配置"""
    
    # ── 文件路径 ──
    input_docx: Path = Path('output/毕业设计.docx')
    spec_docx: Optional[Path] = Path('output/附件7：毕业设计（论文）撰写规范.docx')
    output_digital: Path = Path('output/毕业设计_电子版.docx')
    output_print: Path = Path('output/毕业设计_打印版.docx')
    
    # ── 模式 ──
    print_mode: bool = True
    libreoffice_path: str = field(default_factory=_resolve_libreoffice_path)
    
    # ── 格式规则（从规范模板自动填充，用户对话可覆盖） ──
    # 这些值在规范模板分析（pipeline/spec_reader_v2）时从 spec_docx 读取
    # 如果用户说"页顶空行用单倍行距"，设置 override_blank_line_spacing='auto'
    spec_rules: dict = field(default_factory=dict)
    
    # ── 用户覆盖（对话式修改） ──
    # 示例: override_blank_line_type = 'auto'  # 从固定值改为单倍行距
    override_h1_font: Optional[str] = None
    override_h1_size: Optional[float] = None
    override_blank_line_type: Optional[str] = None  # 'auto' | 'exact'
    
    # ── 节页眉映射 ──
    # 自动从文档结构推导：Front matter (摘要/ABSTRACT/目录) = 各自页眉
    # Body (1-7章) = 奇"XX年 毕业设计" 偶"专业名"
    # Back matter (参考文献/致谢) = 各自页眉
    # 用户可覆盖
    section_headers: dict = field(default_factory=dict)
    
    # 页眉文字模板
    odd_header_template: str = '{year}年 毕业设计'
    even_header_template: str = '计算机科学与技术'
    year: int = 2024
    
    # ── 页脚 ──
    footer_font_size_pt: float = 9  # 小五
    footer_format: str = '第{PAGE}页'
    
    # ── 样式 ID（由规范模板分析填充，用户可覆盖） ──
    style_ids: dict = field(default_factory=dict)
    
    # ── 强制奇数页的节索引（None=全部） ──
    odd_page_section_indices: Optional[list] = None

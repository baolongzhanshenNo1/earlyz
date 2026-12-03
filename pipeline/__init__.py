"""早睡 (EarlyZ) pipeline 包。

v2 流水线四件套（结构自动发现 / 正文排版 / 预处理 / 编排器）及其总入口函数已移除：
那套代码依赖仓库外归档项目才有的 reader/writer，在任何干净机器上都 import 不成功。

现役入口：
    pipeline.agent           Agent 驱动的排版与修复（主入口）
    pipeline.enforce_print   打印版奇数页强制
    cli_new                  命令行入口
"""
from .config import PipelineConfig

__all__ = ['PipelineConfig']

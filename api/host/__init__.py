"""宿主服务层（Host plane，§20 / ADR-019）。

判据：凡是在任何会话存在之前就要解析的能力 = 宿主。
本包内模块全部为进程级服务，与 per-session 的 Agent 调度（agent_loop）显式分离。
调用方向单向：agent_loop → host.*（宿主不反向依赖 agent）。
"""

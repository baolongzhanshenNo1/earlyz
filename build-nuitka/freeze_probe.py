"""freeze_probe：实测 Nuitka standalone exe 里的运行时标志真实值（2026-09-20）。

目的：搞清 _compiled_engine_mode() 为什么在真实 server.exe 里返回 False——
sys.executable 到底是什么、__compiled__ 在哪、sys.frozen 是否存在。
"""
import sys

print("executable:", repr(sys.executable))
print("argv0:", repr(sys.argv[0]))
print("frozen:", repr(getattr(sys, "frozen", None)))
print("sys_has_compiled:", hasattr(sys, "__compiled__"))
print("main_has_compiled:", "__compiled__" in dir(sys.modules.get("__main__", object)))
print("probe_has_compiled:", "__compiled__" in globals())
try:
    from pathlib import Path
    print("exe_name:", Path(sys.executable).name.lower())
except Exception as e:
    print("path_err:", e)

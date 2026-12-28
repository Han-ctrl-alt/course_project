"""课程工作区环境检查：只依赖标准库，任何 Python 3.10+ 都能运行。"""
import platform
import shutil
import subprocess
import sys
 
ok = True
 
version = sys.version_info
print(f"Python: {version.major}.{version.minor}.{version.micro}")
if version < (3, 10):
    print("  [FAIL] 需要 Python 3.10 及以上")
    ok = False
else:
    print("  [OK] 版本满足要求")
 
print(f"操作系统: {platform.platform()}")
 
for tool in ("python", "git"):
    path = shutil.which(tool)
    print(f"{tool} 可执行文件: {path or '未找到'}")
    if path is None:
        ok = False
 
try:
    out = subprocess.check_output(["git", "--version"], text=True, stderr=subprocess.STDOUT).strip()
    print(f"  [OK] {out}")
except Exception as exc:  # noqa: BLE001
    print(f"  [FAIL] git 无法执行: {exc}")
    ok = False
 
print("结论:", "环境通过" if ok else "存在缺失项，请按提示安装")
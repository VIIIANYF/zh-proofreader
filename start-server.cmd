@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PY=python"
where python >nul 2>nul
if errorlevel 1 (
    echo 未在 PATH 中找到 python，请先安装 Python 3.10+ 或手动修改本脚本中的 PY 路径。
    pause
    exit /b 1
)

echo ============================================
echo   zhproof 本地服务
echo   地址：http://127.0.0.1:8765
echo   关闭本窗口即停止服务（或在窗口内按 Ctrl+C）
echo ============================================
echo.

"%PY%" -X utf8 -m zhproof.server --port 8765

echo.
echo 服务已退出（退出码 %ERRORLEVEL%）。
echo 若提示端口被占用，请先关闭已在运行的服务窗口。
pause

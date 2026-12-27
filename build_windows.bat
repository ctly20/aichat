@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==========================================
echo   世界系统 - Windows EXE 构建
echo ==========================================

where py >nul 2>nul
if errorlevel 1 (
  echo 未找到 Python Launcher。请先安装 Python 3.11 或 3.12，并勾选 Add Python to PATH。
  pause
  exit /b 1
)

py -3.11 --version >nul 2>nul
if errorlevel 1 (
  echo 未检测到 Python 3.11，尝试 Python 3.12...
  py -3.12 --version >nul 2>nul
  if errorlevel 1 (
    echo 请安装 Python 3.11 或 3.12。
    pause
    exit /b 1
  )
  set "PY=py -3.12"
) else (
  set "PY=py -3.11"
)

if not exist .venv (
  %PY% -m venv .venv
  if errorlevel 1 goto failed
)
call .venv\Scripts\activate.bat
if errorlevel 1 goto failed

python -m pip install --upgrade pip
if errorlevel 1 goto failed
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto failed

python -m compileall -q .
if errorlevel 1 goto failed
python -m unittest discover -s tests -v
if errorlevel 1 goto failed

python -m PyInstaller --noconfirm --clean WorldSystem.spec
if errorlevel 1 goto failed

if not exist "dist\WorldSystem\WorldSystem.exe" (
  echo 构建命令已结束，但未找到 dist\WorldSystem\WorldSystem.exe。
  goto failed
)

echo.
echo 构建完成：dist\WorldSystem\WorldSystem.exe
echo 程序首次启动后会在 %%LOCALAPPDATA%%\WorldSystem 创建本地数据库。
pause
exit /b 0

:failed
echo.
echo 构建失败。请检查上方错误信息。
pause
exit /b 1

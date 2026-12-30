@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0"

set "NO_PAUSE=0"
set "DO_CLEAN=0"
for %%A in (%*) do (
    if /i "%%~A"=="--no-pause" set "NO_PAUSE=1"
    if /i "%%~A"=="--clean" set "DO_CLEAN=1"
    if /i "%%~A"=="clean" set "DO_CLEAN=1"
)

set "APP_NAME=RhythmEditor"
set "ENTRY=menu.py"
set "ICON=%~dp0mizuki.ico"
for %%I in ("%~dp0..\导出安装包放在这里") do set "OUT_DIR=%%~fI"
set "BUILD_DIR=%~dp0.build_editor"

if not exist "%ENTRY%" (
    echo [错误] 找不到入口文件: %ENTRY%
    set "RESULT=1"
    goto :done
)
if not exist "hit.wav" (
    echo [错误] 找不到音效文件: hit.wav
    set "RESULT=1"
    goto :done
)
if not exist "%ICON%" (
    echo [错误] 找不到编辑器图标: "%ICON%"
    set "RESULT=1"
    goto :done
)

set "PYTHON="
where python >nul 2>nul && set "PYTHON=python"
if not defined PYTHON (
    where py >nul 2>nul && set "PYTHON=py -3"
)
if not defined PYTHON (
    echo [错误] 未找到 Python，请先安装 Python 并加入 PATH。
    set "RESULT=1"
    goto :done
)

%PYTHON% -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo [提示] 未检测到 PyInstaller，正在自动安装...
    %PYTHON% -m pip install pyinstaller
    if errorlevel 1 (
        echo [错误] PyInstaller 安装失败。
        set "RESULT=1"
        goto :done
    )
)

if "%DO_CLEAN%"=="1" (
    echo [清理] 正在删除旧的构建缓存...
    if exist "%BUILD_DIR%" rmdir /s /q "%BUILD_DIR%"
)

if not exist "%OUT_DIR%" mkdir "%OUT_DIR%"
if not exist "%BUILD_DIR%" mkdir "%BUILD_DIR%"

echo [打包] 从游戏工程生成内置 Windows 预览器...
%PYTHON% -X utf8 "%~dp0build_preview.py"
if errorlevel 1 (
    set "RESULT=1"
    goto :done
)

echo [打包] 正在快速打包 %APP_NAME%.exe ...
echo        入口: %ENTRY%
echo        输出: %OUT_DIR%\%APP_NAME%.exe
echo.

rem 解包至系统临时目录，允许在只读目录中启动；退出时自动清理。
%PYTHON% -m PyInstaller ^
    --noconfirm ^
    --onefile ^
    --noconsole ^
    --name "%APP_NAME%" ^
    --icon "%ICON%" ^
    --distpath "%OUT_DIR%" ^
    --workpath "%BUILD_DIR%\work" ^
    --specpath "%BUILD_DIR%" ^
    --paths "%~dp0." ^
    --add-data "%~dp0hit.wav;." ^
    --add-data "%ICON%;." ^
    --add-data "%BUILD_DIR%\preview\RhythmPreview.exe;preview" ^
    --add-data "%BUILD_DIR%\preview\RhythmPreview.pck;preview" ^
    --add-data "%BUILD_DIR%\preview\Godot-LICENSE.txt;preview" ^
    "%ENTRY%"

set "RESULT=%errorlevel%"
echo.
if not "%RESULT%"=="0" (
    echo [失败] 打包失败（错误码 %RESULT%）。如果 %APP_NAME%.exe 正在运行，请先关闭后重试。
    goto :done
)

echo [完成] 已生成: %OUT_DIR%\%APP_NAME%.exe
for %%F in ("%OUT_DIR%\%APP_NAME%.exe") do echo        大小: %%~zF 字节

:done
popd
if "%NO_PAUSE%"=="0" pause
exit /b %RESULT%

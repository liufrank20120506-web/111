"""仅打包时运行。把游戏工程导出为独立的 Windows 预览程序和配套资源包。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


EDITOR = Path(__file__).resolve().parent
PROJECT = EDITOR.parent / "游戏" / "godot_tunnel_player"
BUILD = EDITOR / ".build_editor"
PREVIEW = BUILD / "preview"


def godot_executable():
    exe = "Godot_v4.8-stable_win64.exe"
    for candidate in (os.environ.get("GODOT_EXE"), EDITOR.parent / "工具" / "Godot" / exe,
                      Path.home() / "Downloads" / exe / exe,
                      shutil.which("godot4"), shutil.which("godot")):
        if candidate and Path(candidate).is_file():
            return Path(candidate).resolve()
    raise RuntimeError("请将环境变量 GODOT_EXE 设为 Godot 4.8 可执行文件的完整路径。")


def build():
    godot = godot_executable()
    if not (PROJECT / "project.godot").is_file():
        raise RuntimeError(f"未找到游戏工程：{PROJECT}")
    PREVIEW.mkdir(parents=True, exist_ok=True)
    log = BUILD / "preview-export.log"
    # 每次都用当前源码重新导出。临时工程隔离导入缓存，避免影响开发中的工程和 Android 构建。
    with tempfile.TemporaryDirectory(dir=BUILD) as folder:
        work = Path(folder)
        project = work / "game"
        shutil.copytree(PROJECT, project, ignore=shutil.ignore_patterns(
            ".godot", ".git", "android", "*.zip", "*.apk", "preview*.png*"))
        player = work / "RhythmPreview.exe"
        pack = player.with_suffix(".pck")
        env = dict(os.environ, TEMP=str(work), TMP=str(work))
        # 从本次构建用的 Godot 获取许可文本，离线也能在编辑器中查看。
        notices = work / "Godot-LICENSE.txt"
        script = work / "notices.gd"
        script.write_text("""extends SceneTree
func _initialize():
    var file = FileAccess.open(OS.get_cmdline_user_args()[0], FileAccess.WRITE)
    file.store_line(Engine.get_license_text())
    for part in Engine.get_copyright_info():
        file.store_line(part.name)
        for entry in part.parts:
            file.store_line("\\n".join(entry.copyright))
            file.store_line(entry.license)
    var licenses = Engine.get_license_info()
    for key in licenses:
        file.store_line(key)
        file.store_line(licenses[key])
    file.close()
    quit()
""", encoding="utf-8")
        subprocess.run([godot, "--headless", "--path", project, "--script", script,
                        "--", notices], env=env, timeout=45, check=True)
        result = subprocess.run([
            godot, "--headless", "--path", project, "--log-file", log,
            "--export-release", "Editor Preview", player,
        ], env=env, capture_output=True, timeout=180)
        output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
        log.write_text(output.replace("\r\n", "\n"), encoding="utf-8")
        # Godot 在写入 project.binary 失败时仍可能返回 0 并留下不完整的 PCK。
        failures = [line for line in output.splitlines()
                    if "ERROR:" in line and "Failed to read the root certificate store" not in line]
        if (result.returncode or failures
                or not player.is_file() or not player.stat().st_size
                or not pack.is_file() or not pack.stat().st_size):
            print(output[-2200:], file=sys.stderr)
            raise RuntimeError(f"Windows 预览器导出失败，请检查 Godot 发布模板和日志：{log}")
        for file in (player, pack, notices):
            file.replace(PREVIEW / file.name)
        print(f"已生成内置预览器：{PREVIEW}")


if __name__ == "__main__":
    try:
        build()
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"预览器打包失败：{error}")

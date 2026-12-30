"""谱面库的读写。本文件不含界面代码。

谱面库默认放在 CUSTOM_LIBRARY_DIR；那里不允许写入时，改存到当前用户的
数据目录（%LOCALAPPDATA%\\RhythmEditor）。每个项目是一个文件夹：
    project.json     谱面数据
    cover-*.jpg/png  封面
    music-*.mp3/ogg  音乐
"""

import json
import math
import os
import shutil
import sys
import time
import uuid
from pathlib import Path



def _user_data_dir():
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    return Path(base) if base else Path.home() / ".local" / "share"


# 想换保存位置，改这一行；留空则使用备用位置
CUSTOM_LIBRARY_DIR = r"C:\Users\frank\Documents\here"

FALLBACK_LIBRARY_DIR = _user_data_dir() / "RhythmEditor" / "chart_library"
LIBRARY_DIR = (Path(CUSTOM_LIBRARY_DIR)
               if os.name == "nt" and CUSTOM_LIBRARY_DIR
               else FALLBACK_LIBRARY_DIR)
# 旧版本把谱面库放在程序旁边；其中的项目仍然列出
_APP_DIR = (Path(sys.executable).resolve().parent
            if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parent)
OLD_LIBRARY_DIR = _APP_DIR / "chart_library"
PROJECT_FILE = "project.json"
COVER_TYPES = (".jpg", ".jpeg", ".png")
MUSIC_TYPES = (".mp3", ".ogg")


CREDIT_FIELDS = {"composer": "曲师", "illustrator": "画师", "charter": "谱师"}


def song_credits(data):
    """旧工程与旧 ZIP 可以没有署名，缺失的字段显示为空。"""
    return {key: data[key].strip() if isinstance(data.get(key), str) else ""
            for key in CREDIT_FIELDS}


def preview_clip(data):
    """试听起止点使用原曲秒数，旧工程或无效的可选字段沿用游戏自动片段。"""
    clip = data.get("preview_clip")
    if not isinstance(clip, dict):
        return None
    start, end = clip.get("start_seconds"), clip.get("end_seconds")
    if (type(start) in (int, float) and type(end) in (int, float)
            and 0 <= start < end < math.inf):
        return {"start_seconds": start, "end_seconds": end}
    return None


def new_project(name="未命名", bpm=120, duration=30, cover=None, music=None):
    """新项目数据。cover / music 此时是用户所选文件的完整路径。"""
    return {
        "name": name, "bpm": bpm, "subdivision": 4, "duration": duration,
        **dict.fromkeys(CREDIT_FIELDS, ""),
        "fence_count": 8, "music_offset_ms": 0, "preview_clip": None,
        "cover": cover, "music": music,
        "notes": [], "events": None,  # None 表示使用默认事件条
        # 天键轨道单独存档；手动线、删除屏蔽和已固定的自动线分别保存。
        # sky_auto_links 为 None 表示旧项目尚未建立自动线，首次读入时迁移。
        "sky_notes": [], "sky_links": [], "sky_blocked_links": [],
        "sky_auto_links": None,
    }


def save_project(project_dir, data):
    """保存项目，把封面和音乐复制进项目文件夹。返回项目文件夹。

    project_dir 为 None 时新建文件夹；原文件夹不允许写入时，
    改为在谱面库里另建一份。data 不会被修改。
    """
    if project_dir is not None:
        try:
            _write_project(Path(project_dir), data)
            return Path(project_dir)
        except PermissionError:
            pass

    folder = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    roots = list(dict.fromkeys((LIBRARY_DIR, FALLBACK_LIBRARY_DIR)))
    for root in roots:
        new_dir = root / folder
        try:
            _write_project(new_dir, data)
            return new_dir
        except OSError:
            shutil.rmtree(new_dir, ignore_errors=True)  # 不留下半成品
            if root == roots[-1]:
                raise


def _replace(source, target, attempts=6):
    """替换文件；杀毒软件或同步盘短暂占用时稍后重试。"""
    for attempt in range(attempts):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.25)


def _write_project(project_dir, data):
    project_dir.mkdir(parents=True, exist_ok=True)
    stored = dict(data)
    sources = {}
    for key in ("cover", "music"):
        if not data[key]:
            continue
        source = Path(data[key])
        if not source.is_file():
            raise FileNotFoundError(f"找不到项目的{key}文件：{source}")
        sources[key] = source

    for key in ("cover", "music"):
        source = sources.get(key)
        if source is None:
            continue
        if source.resolve().parent == project_dir.resolve():
            stored[key] = source.name  # 已在项目内，无需复制
            continue
        # 每次用新文件名，不去覆盖可能正被播放器占用的旧文件
        name = f"{key}-{uuid.uuid4().hex[:8]}{source.suffix.lower()}"
        shutil.copyfile(source, project_dir / name)
        stored[key] = name  # 项目内只记文件名，整个库可以搬走
    stored["modified"] = time.time()

    temp = project_dir / (PROJECT_FILE + ".tmp")
    with open(temp, "w", encoding="utf-8") as file:
        # 一次编码并写入，避免自动保存大谱面时在主线程逐字段写文件。
        file.write(json.dumps(stored, ensure_ascii=False, indent=2))
    _replace(temp, project_dir / PROJECT_FILE)

    # 清掉不再使用的旧封面/音乐；删不掉也不影响已完成的保存
    for key, types in (("cover", COVER_TYPES), ("music", MUSIC_TYPES)):
        for old in project_dir.glob(key + "*"):
            if old.suffix.lower() in types and old.name != stored[key]:
                try:
                    old.unlink()
                except OSError:
                    pass


def load_project(project_dir):
    """读取项目；cover / music 转为完整路径，文件丢失则为 None。"""
    project_dir = Path(project_dir)
    with open(project_dir / PROJECT_FILE, encoding="utf-8") as file:
        saved = json.load(file)
    if not isinstance(saved, dict):
        raise ValueError("项目文件的最外层必须是对象。")
    data = {**new_project(), **saved}
    data["preview_clip"] = preview_clip(data)

    if not isinstance(data.get("name"), str):
        raise ValueError("项目名称无效。")
    for key in ("bpm", "subdivision", "duration", "fence_count",
                "music_offset_ms"):
        value = data.get(key)
        try:
            is_number = (isinstance(value, (int, float))
                         and not isinstance(value, bool)
                         and math.isfinite(value))
            whole_number = is_number and int(value) == value
        except (OverflowError, TypeError, ValueError):
            whole_number = False
        if not whole_number:
            raise ValueError(f"项目字段 {key} 无效。")
        data[key] = int(value)

    notes = data.get("notes")
    if not isinstance(notes, list):
        raise ValueError("项目字段 notes 必须是数组。")
    for index, note in enumerate(notes):
        if not isinstance(note, dict) or note.get("kind") not in (
                "short", "long", "yellow"):
            raise ValueError(f"项目音符 notes[{index}] 无效。")
        for key in ("x_norm", "start", "duration"):
            value = note.get(key)
            try:
                valid = (isinstance(value, (int, float))
                         and not isinstance(value, bool)
                         and math.isfinite(value))
            except (OverflowError, TypeError, ValueError):
                valid = False
            if not valid:
                raise ValueError(f"项目音符 notes[{index}].{key} 无效。")
        if note["start"] < 0 or note["duration"] <= 0:
            raise ValueError(f"项目音符 notes[{index}] 的时间无效。")

    events = data.get("events")
    if events is not None and not isinstance(events, list):
        raise ValueError("项目字段 events 必须是数组或 null。")
    for index, event in enumerate(events or []):
        if not isinstance(event, dict) or event.get("lane") not in (
                "speed", "rotate"):
            raise ValueError(f"项目事件 events[{index}] 无效。")
        for key in ("start", "duration", "start_value", "end_value"):
            value = event.get(key)
            try:
                valid = (isinstance(value, (int, float))
                         and not isinstance(value, bool)
                         and math.isfinite(value))
            except (OverflowError, TypeError, ValueError):
                valid = False
            if not valid:
                raise ValueError(f"项目事件 events[{index}].{key} 无效。")
        if event["start"] < 0 or event["duration"] <= 0:
            raise ValueError(f"项目事件 events[{index}] 的时间无效。")

    if not isinstance(data.get("sky_notes"), list):
        raise ValueError("项目字段 sky_notes 必须是数组。")
    for key in ("cover", "music"):
        if data.get(key) is not None and not isinstance(data[key], str):
            raise ValueError(f"项目字段 {key} 无效。")
    modified = data.get("modified", 0)
    try:
        valid_modified = (isinstance(modified, (int, float))
                          and not isinstance(modified, bool)
                          and math.isfinite(modified))
    except (OverflowError, TypeError, ValueError):
        valid_modified = False
    if not valid_modified:
        raise ValueError("项目字段 modified 无效。")

    for key in ("cover", "music"):
        if data[key]:
            path = project_dir / data[key]
            data[key] = str(path) if path.is_file() else None
    return data


def list_projects():
    """返回 (项目列表, 读取失败的数量)，最近修改的排在前面。"""
    projects, broken = [], 0
    for root in dict.fromkeys(
            (LIBRARY_DIR, FALLBACK_LIBRARY_DIR, OLD_LIBRARY_DIR)):
        try:
            folders = list(root.iterdir()) if root.is_dir() else []
        except OSError:
            continue
        for folder in folders:
            try:
                if (folder / PROJECT_FILE).is_file():
                    projects.append((folder, load_project(folder)))
            except (OSError, ValueError, TypeError):
                broken += 1
    projects.sort(key=lambda item: item[1].get("modified", 0), reverse=True)
    return projects, broken

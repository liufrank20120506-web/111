"""把编辑器里的谱面导出成独立的、方便 Godot 读取的 ZIP 包。

ZIP 包根目录固定为：
    chart.json   全部谱面数据和资源路径（UTF-8，带缩进的 JSON）
    README.md    字段说明和 Godot 4 读取示例
    audio.*      原始音频，文件名固定为 audio，保留真实扩展名
    cover.*      原始封面，文件名固定为 cover，保留真实扩展名

这个模块不依赖 Qt。界面层传入 ``MainWindow.project_data()`` 的结果即可。
导出过程不修改传入的数据，也不会重新编码音频或图片。
"""

import json
import os
import re
import tempfile
import time
import zipfile
import wave
from pathlib import Path

import library
import easing


CHART_JSON_NAME = "chart.json"
README_NAME = "README.md"
FORMAT_NAME = "rhythm-editor-chart"
FORMAT_VERSION = 1


class ExportError(Exception):
    """可以直接展示给用户的导出错误。"""


# 内部名、ZIP 根目录下的固定文件名、界面里的名称、允许的扩展名
ASSET_RULES = (
    ("audio", "music", "audio", "音乐", library.MUSIC_TYPES),
    ("cover", "cover", "cover", "封面", library.COVER_TYPES),
)


def _asset_info(data, key, archive_stem, label, allowed_suffixes, *, preview=False):
    source = data.get(key)
    if not source:
        raise ExportError(
            f"缺少{label}文件：请先在“音乐信息”中上传{label}，再导出 ZIP。")

    path = Path(source)
    suffix = path.suffix.lower()
    if suffix not in allowed_suffixes:
        if key == "music":
            expected = "MP3 或 OGG"
        else:
            expected = "JPG 或 PNG"
        raise ExportError(f"{label}只支持 {expected} 文件：{path.name}")
    if not path.is_file():
        raise ExportError(f"找不到{label}文件：{path}\n请重新上传{label}后再导出。")
    if key == "music":
        # 有些下载的 .mp3 实际是 Ogg，按文件头标注包内格式，保留原始音频字节。
        try:
            with path.open("rb") as audio:
                header = audio.read(64)
        except OSError as error:
            raise ExportError(f"无法读取音乐：{path.name}（{error}）") from error
        if b"ftyp" in header or (header.startswith(b"OggS") and b"OpusHead" in header):
            if not preview:
                raise ExportError("音乐实际为 MP4 或 Opus，请转为 MP3 或 Ogg Vorbis 后再导出，直接改名无法播放。")
            suffix = ".wav"
        elif header.startswith(b"OggS"):
            suffix = ".ogg"
        elif header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 0xFF
                                         and header[1] & 0xE0 == 0xE0):
            suffix = ".mp3"
    entry = {
        "path": f"{archive_stem}{suffix}",
        "original_filename": path.name,
    }
    return entry, path


def _resolve_assets(data, *, preview=False):
    """返回 {种类: (JSON 中的资源信息, 源文件 Path)}，一次性报告全部缺失。"""
    resolved = {}
    errors = []
    for kind, key, stem, label, suffixes in ASSET_RULES:
        # 草稿可先写谱再补资源，正式导出仍要求音乐和封面齐全。
        if preview and not data.get(key):
            continue
        try:
            resolved[kind] = _asset_info(
                data, key, stem, label, suffixes, preview=preview)
        except ExportError as error:
            errors.append(str(error))
    if errors:
        raise ExportError("\n".join(errors))
    return resolved


def validate_assets(data):
    """确认音乐和封面都存在且格式受支持；不创建任何文件。"""
    _resolve_assets(data)


def _normalise_pairs(pairs, canonical=False):
    """把连线键的二元组转成列表，并丢弃不是一对整数的项。"""
    result = set()
    for pair in pairs or []:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        first, second = pair
        if (not isinstance(first, int) or isinstance(first, bool)
                or not isinstance(second, int) or isinstance(second, bool)
                or first == second):
            continue
        if canonical and first > second:
            first, second = second, first
        result.add((first, second))
    return [list(pair) for pair in sorted(result)]


def _build_document(data, assets):
    notes = [
        {
            "kind": item["kind"],
            "x_norm": float(item["x_norm"]),
            "start_seconds": float(item["start"]),
            "duration_seconds": float(item["duration"]),
        }
        for item in (data.get("notes") or [])
    ]
    notes.sort(key=lambda item: item["start_seconds"])

    events = [
        {
            "lane": item["lane"],
            "start_seconds": float(item["start"]),
            "duration_seconds": float(item["duration"]),
            "start_value": float(item["start_value"]),
            "end_value": float(item["end_value"]),
            **easing.event_fields(item),
        }
        for item in (data.get("events") or [])
    ]
    events.sort(key=lambda item: (item["start_seconds"], item["lane"]))

    sky_notes = [
        {
            "uid": int(item["uid"]),
            "kind": item["kind"],
            "x_norm": float(item["x_norm"]),
            "start_seconds": float(item["start"]),
            "duration_seconds": float(item["duration"]),
            "height": float(item["height"]),
            **({"template_path": True} if item.get("template_path") is True else {}),
        }
        for item in (data.get("sky_notes") or [])
    ]
    sky_notes.sort(key=lambda item: (item["start_seconds"], item["uid"]))

    manual = _normalise_pairs(data.get("sky_links"), canonical=True)
    automatic = _normalise_pairs(data.get("sky_auto_links"))
    blocked = _normalise_pairs(data.get("sky_blocked_links"), canonical=True)
    manual_set = {tuple(pair) for pair in manual}
    automatic_canonical = {
        tuple(sorted(pair)) for pair in automatic
    }
    blocked_set = {tuple(pair) for pair in blocked}
    # 画面上实际应画出的白线：手动线始终有效；自动线要被删除屏蔽排除。
    visible = sorted(manual_set | (automatic_canonical - blocked_set))

    return {
        "format": FORMAT_NAME,
        "format_version": FORMAT_VERSION,
        "name": str(data.get("name", "未命名")),
        **library.song_credits(data),
        "bpm": int(data["bpm"]),
        "subdivision": int(data["subdivision"]),
        "duration_seconds": float(data["duration"]),
        "fence_count": int(data["fence_count"]),
        "music_offset_ms": int(data.get("music_offset_ms", 0)),
        "preview_clip": library.preview_clip(data),
        "assets": assets,
        "notes": notes,
        "events": events,
        "sky_notes": sky_notes,
        "sky_connections": {
            "manual": manual,
            "automatic": automatic,
            "blocked": blocked,
            "visible": [list(pair) for pair in visible],
        },
    }


def build_chart_document(data):
    """把 ``project_data()`` 转成 chart.json 对应的字典（不写文件）。"""
    resolved = _resolve_assets(data)
    assets = {kind: value[0] for kind, value in resolved.items()}
    try:
        return _build_document(data, assets)
    except (KeyError, TypeError, ValueError) as error:
        raise ExportError(f"谱面数据不完整或格式有误：{error}") from error


README_TEMPLATE = """# 谱面 ZIP 包说明

这个 ZIP 由 **Rhythm Editor - Trackless** 导出，是一份完整的游戏谱面包。
所有文件都在压缩包根目录，没有嵌套文件夹：

| 文件 | 内容 |
| --- | --- |
| `chart.json` | 全部谱面数据，UTF-8 编码、带缩进，可以直接用文本编辑器查看 |
| `__AUDIO_PATH__` | 原始音频文件，字节内容没有改动 |
| `__COVER_PATH__` | 原始封面图片，字节内容没有改动 |
| `README.md` | 这份说明 |

本次导出有 __NOTE_COUNT__ 个常规音符、__SKY_COUNT__ 个天键、__EVENT_COUNT__ 条事件。
**不要写死音频或封面的扩展名**：请从 `chart.json` 的
`assets.audio.path` 和 `assets.cover.path` 读取实际文件名。

## chart.json 顶层字段

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `format` | 字符串 | 固定为 `rhythm-editor-chart` |
| `format_version` | 整数 | 当前为 `1`；以后若字段不兼容会增大此数字 |
| `name` | 字符串 | 歌曲名称，可含中文 |
| `composer` / `illustrator` / `charter` | 字符串 | 曲师、画师、谱师，未填写时为空字符串 |
| `bpm` | 整数 | 每分钟拍数 |
| `subdivision` | 整数 | 每拍细分成几格；每格时长 = 60 / bpm / subdivision 秒 |
| `duration_seconds` | 小数 | 谱面时间轴总长度（秒），不一定等于音乐文件的实际时长 |
| `fence_count` | 整数 | 编辑器里常规轨道的栅栏份数，属于版面信息，可忽略 |
| `music_offset_ms` | 整数 | 编辑器节拍线的偏移（毫秒）；只影响节拍线，音符时间无需再加它 |
| `preview_clip` | 对象或 null | 选曲试听的 `start_seconds` 和 `end_seconds` 是原曲起止秒数。缺失或 null 时自动选段，不影响游玩 |
| `assets` | 对象 | ZIP 内音频和封面的路径，见下表 |
| `notes` | 数组 | 常规轨道的绿色短键、蓝色长键、黄键 |
| `events` | 数组 | 速度与旋转事件条 |
| `sky_notes` | 数组 | 天键轨道的深蓝键和白键 |
| `sky_connections` | 对象 | 天键之间的白线，使用天键的 `uid` 表示 |

所有时间单位都是 **秒**，从曲目 / 音频开头计起；数组已按开始时间升序排列。
常规音符和天键的 `x_norm` 都是横向中心坐标：`0.0` 是最左边界，`1.0` 是最右边界，
中间可以按比例换算成你游戏的轨道宽度。常规音符的 `x_norm` 在旋转平移后可能超出
`0～1`；天键的 `x_norm` 始终在 `0～1`。

### assets

```json
"assets": {
  "audio": {
    "path": "__AUDIO_PATH__",
    "original_filename": "原始音频文件名（仅供辨认）"
  },
  "cover": {
    "path": "__COVER_PATH__",
    "original_filename": "原始封面文件名（仅供辨认）"
  }
}
```

`path` 是相对于 ZIP 根目录的文件名，可直接传给 Godot 的 `ZIPReader.read_file()`；
`original_filename` 只是来源文件名，不包含用户电脑上的文件夹路径。

### notes（常规轨道）

```json
{"kind": "short", "x_norm": 0.5, "start_seconds": 1.0, "duration_seconds": 0.125}
```

| 字段 | 含义 |
| --- | --- |
| `kind` | `short` 绿色短键、`long` 蓝色长键、`yellow` 黄色键 |
| `x_norm` | 音符中心的横向归一化位置 |
| `start_seconds` | 音符落到判定线的时刻（秒） |
| `duration_seconds` | `short` / `yellow` 为编辑器的单格时长；`long` 为按住持续时长（秒） |

### sky_notes（天键轨道）

```json
{"uid": 7, "kind": "sky_white", "x_norm": 0.3, "start_seconds": 2.0, "duration_seconds": 0.125, "height": 3.5}
```

| 字段 | 含义 |
| --- | --- |
| `uid` | 本谱面内唯一的天键编号；连线通过它指向天键 |
| `kind` | `sky_blue` 深蓝键，或 `sky_white` 白键 |
| `x_norm` | 天键中心的横向归一化位置（0～1） |
| `start_seconds` | 判定时刻（秒） |
| `duration_seconds` | 编辑器里的单格时长（秒） |
| `height` | 高度，范围 0～8，可以有最多 6 位小数 |

天键在编辑器中的不透明度随高度线性增加：
`opacity = 0.25 + 0.75 * height / 8.0`（高度 0 为 25%，高度 8 为 100%）。
编辑器配色：短键 `#52C99B`、长键 `#579BEB`、黄键 `#FFD43B`、
深蓝键 `#1D4ED8`、白键 `#F5F8FF`。配色不是强制玩法，可按游戏美术替换。

### events（速度 / 旋转事件条）

```json
{"lane": "speed", "start_seconds": 0.0, "duration_seconds": 0.5, "start_value": 5.0, "end_value": 10.0, "easing": "sine_in_out"}
```

| 字段 | 含义 |
| --- | --- |
| `lane` | `speed` 速度栏，或 `rotate` 旋转栏 |
| `start_seconds` | 事件条开始时刻（秒） |
| `duration_seconds` | 事件条持续时长（秒） |
| `start_value` | 开始时数值；`speed` 无单位，`rotate` 单位为度（°） |
| `end_value` | 结束时数值 |
| `easing` | 事件内的缓动函数名。缺失或未知时按直线 `linear` 处理 |

对预设模板，将事件内的时间比例 t 代入缓动函数，数值为 `start_value + (end_value - start_value) * easing(t)`。
模板名由 `sine`、`quad`、`cubic`、`quart`、`quint`、`expo`、`circ`、`bounce`
之一加上 `_in`、`_out` 或 `_in_out` 构成。另有平滑过渡 `smoothstep`。

自定义曲线使用 `"easing": "custom"`。字段 `control_points` 只存中间点，例如
`[[0.25, 8], [0.75, 3]]`。每对数字依次为时间比例（严格递增，介于 0 和 1 之间）
和实际速度或旋转角。固定首尾取自 `start_value` 和 `end_value`。相邻点间使用三次
Hermite 插值，端点切线取相邻段斜率，内部切线取相邻同向斜率的调和平均，转向或平段时为零。

同一栏的事件条不重叠；某个事件结束后、下一个事件开始前，数值保持前一个事件的
结束值。没有更早事件时使用默认值：`speed = 5.0`，`rotate = 0.0`。
`speed` 是编辑器里的速度事件值（不是 BPM）；游戏可自行决定它如何影响音符流速。
`rotate` 的范围是 -360°～360°，常规轨道在编辑器里会按旋转值横向平移和循环延伸；
游戏也可以自行决定旋转的玩法表现，导出数据不会替游戏做这个决定。

### sky_connections（天键白线）

```json
"sky_connections": {
  "manual": [[1, 2]],
  "automatic": [[2, 3]],
  "blocked": [],
  "visible": [[1, 2], [2, 3]]
}
```

每一对数字都是两个天键的 `uid`，白线没有方向。

- `visible`：**游玩时实际需要绘制的白线**。可以直接用这个数组。
- `manual`：编辑器中手动连接的白线。
- `automatic`：编辑器自动建立的白线记录，方向按建立时保存，仅供还原编辑器状态。
- `blocked`：编辑器中删除过的自动线屏蔽记录。

`visible` 已按“手动线全部保留、自动线排除被屏蔽项”计算完成，不需要在游戏里再算一次。

## Godot 4 读取 ZIP 的最小示例

把导出的 ZIP 放到 Godot 项目能访问的位置（例如 `user://song.zip`），
然后可以用 `ZIPReader` 直接读取，不需要先手动解压：

```gdscript
extends Node

func load_chart_zip(zip_path: String) -> Dictionary:
    var zip := ZIPReader.new()
    if zip.open(zip_path) != OK:
        push_error("无法打开 ZIP：" + zip_path)
        return {}

    var chart_text := zip.read_file("chart.json").get_string_from_utf8()
    var chart = JSON.parse_string(chart_text)
    if not (chart is Dictionary):
        zip.close()
        push_error("chart.json 不是有效的 JSON 对象")
        return {}

    var audio_path: String = chart["assets"]["audio"]["path"]
    var cover_path: String = chart["assets"]["cover"]["path"]
    var audio_bytes := zip.read_file(audio_path)
    var cover_bytes := zip.read_file(cover_path)
    zip.close()

    var stream: AudioStream = null
    if audio_path.ends_with(".ogg"):
        stream = AudioStreamOggVorbis.load_from_buffer(audio_bytes)
    elif audio_path.ends_with(".mp3"):
        stream = AudioStreamMP3.load_from_buffer(audio_bytes)

    var image := Image.new()
    var image_error: Error
    if cover_path.ends_with(".png"):
        image_error = image.load_png_from_buffer(cover_bytes)
    else:
        image_error = image.load_jpg_from_buffer(cover_bytes)
    var texture: Texture2D = null
    if image_error == OK:
        texture = ImageTexture.create_from_image(image)

    return {"chart": chart, "audio_stream": stream, "cover_texture": texture}
```

用法示例：

```gdscript
var pack := load_chart_zip("user://song.zip")
var chart: Dictionary = pack["chart"]
$AudioStreamPlayer.stream = pack["audio_stream"]
$AudioStreamPlayer.play()
for note in chart["notes"]:
    print(note["start_seconds"], note["kind"], note["x_norm"])
```

注意：

- 上面的代码只是读取数据的最小骨架，不含判定、绘制或铺面逻辑。
- `JSON.parse_string()` 读出的数字都是浮点数；用于索引或整型字段时可按需 `int(...)`。
- 如果要把 ZIP 打进最终导出的游戏而不是放在 `user://`，需在 Godot 的导出预设里
  把 `*.zip` 加进“非资源文件”过滤器，并确认目标包包含该 ZIP。
- `AudioStreamMP3.load_from_buffer()` 与 `AudioStreamOggVorbis.load_from_buffer()`
  在较新的 Godot 4 中可用；如果所用版本没有其中一个，可改用对应格式的音频，
  或在导入前自行转码为 OGG。
"""


def _readme_for(document):
    return (README_TEMPLATE
            .replace("__AUDIO_PATH__", document["assets"]["audio"]["path"])
            .replace("__COVER_PATH__", document["assets"]["cover"]["path"])
            .replace("__NOTE_COUNT__", str(len(document["notes"])))
            .replace("__SKY_COUNT__", str(len(document["sky_notes"])))
            .replace("__EVENT_COUNT__", str(len(document["events"]))))


def _replace_file(source, target, attempts=6):
    for attempt in range(attempts):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.15)


def export_chart_zip(data, destination, *, preview=False, preview_audio=None):
    """把谱面和原始资源写成一个 ``.zip``，返回目标 Path。

    先写到同目录的临时文件，全部成功后才替换目标；失败不会留下半成品，
    也不会破坏原本已经存在的同名文件。仅编辑器临时预览允许缺少资源。
    """
    destination = Path(destination)
    resolved = _resolve_assets(data, preview=preview)
    pcm = None
    if "audio" in resolved and resolved["audio"][0]["path"] == "audio.wav":
        if preview_audio is None or preview_audio.decoder is not None:
            raise ExportError("音乐正在解码，请稍后再试。")
        pcm = preview_audio.pcm
        if not pcm:
            raise ExportError("音乐解码失败，请检查文件或更换音乐。")
    assets = {kind: value[0] for kind, value in resolved.items()}
    try:
        document = _build_document(data, assets)
        chart_text = json.dumps(
            document, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    except (KeyError, TypeError, ValueError) as error:
        raise ExportError(f"谱面数据不完整或无法写成合法 JSON：{error}") from error
    readme_text = None if preview else _readme_for(document)

    if destination.exists() and destination.is_dir():
        raise ExportError(f"导出位置是一个文件夹，请填写 .zip 文件名：{destination}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        handle, temp_name = tempfile.mkstemp(
            prefix=".rhythm-export-", suffix=".tmp",
            dir=str(destination.parent))
        os.close(handle)
        with zipfile.ZipFile(
                temp_name, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                CHART_JSON_NAME, chart_text,
                compress_type=zipfile.ZIP_DEFLATED)
            if readme_text is not None:
                archive.writestr(
                    README_NAME, readme_text,
                    compress_type=zipfile.ZIP_DEFLATED)
            # 音频、图片本身通常已经压缩，直接存储更快，也保证字节不变。
            for info, path in resolved.values():
                if pcm is not None and info["path"] == "audio.wav":
                    from editor_audio import RATE
                    with archive.open("audio.wav", "w") as output, wave.open(output, "wb") as wav:
                        wav.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
                        wav.writeframes(pcm)
                    continue
                archive.write(str(path), arcname=info["path"],
                              compress_type=zipfile.ZIP_STORED)
        _replace_file(temp_name, destination)
    finally:
        if temp_name and os.path.exists(temp_name):
            try:
                os.unlink(temp_name)
            except OSError:
                pass
    return destination


def ensure_zip_path(path):
    """保存对话框的路径没写扩展名时，自动补上 .zip。"""
    text = os.fspath(path)
    return Path(text if text.lower().endswith(".zip") else text + ".zip")


_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


def suggested_zip_filename(name):
    """把项目名称变成安全的建议 ZIP 文件名（保留中文）。"""
    stem = _INVALID_FILENAME_CHARS.sub("_", str(name or ""))
    stem = stem.strip().rstrip(". ")
    if stem.lower().endswith(".zip"):
        stem = stem[:-4].rstrip(". ")
    stem = stem[:80].rstrip(". ")
    if not stem:
        stem = "chart"
    if stem.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES:
        stem = "_" + stem
    return stem + ".zip"

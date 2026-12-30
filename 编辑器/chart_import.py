"""把 chart_export 导出的谱面 ZIP 导入到谱面库。本模块不依赖 Qt。

只按固定文件名读取 chart.json、音频和封面，不做整包解压，
因此 ZIP 里的其他内容（包括恶意路径）不会被写到磁盘上。
每次导入都新建一个项目，不会覆盖已有项目。
"""

import json
import lzma
import math
import shutil
import tempfile
import zipfile
import zlib
from pathlib import Path

import chart_export
import easing
import library

# 解压后的大小上限，防止异常的 ZIP 占满内存或磁盘
MAX_CHART_BYTES = 20 * 1024 * 1024
MAX_ASSET_BYTES = {"audio": 500 * 1024 * 1024, "cover": 50 * 1024 * 1024}


class ChartImportError(Exception):
    """可以直接展示给用户的导入错误。"""


def _find_chart(archive):
    """返回 chart.json 所在的前缀。允许整包外面多套一层文件夹。"""
    names = archive.namelist()
    if chart_export.CHART_JSON_NAME in names:
        return ""
    nested = [name for name in names
              if name.count("/") == 1
              and name.endswith("/" + chart_export.CHART_JSON_NAME)
              and not name.startswith("__MACOSX/")]
    if len(nested) != 1:
        raise ChartImportError("ZIP 里找不到唯一的 chart.json，不是谱面包。")
    return nested[0][:-len(chart_export.CHART_JSON_NAME)]


def _entry(archive, name, limit):
    try:
        info = archive.getinfo(name)
    except KeyError:
        raise ChartImportError(f"ZIP 里缺少文件：{name}") from None
    if info.file_size > limit:
        raise ChartImportError(f"ZIP 里的文件过大：{name}")
    return info


def _extract_asset(archive, prefix, document, kind, suffixes, folder):
    """把音频或封面解到临时文件夹，返回路径。"""
    relative = document["assets"][kind]["path"]
    suffix = Path(str(relative)).suffix.lower()
    if suffix not in suffixes:
        raise ChartImportError(f"不支持的资源格式：{relative}")
    info = _entry(archive, prefix + relative, MAX_ASSET_BYTES[kind])
    target = folder / (kind + suffix)  # 文件名自定，不使用 ZIP 里的路径
    with archive.open(info) as source, open(target, "wb") as output:
        shutil.copyfileobj(source, output)
    return str(target)


def _number(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("出现了无效的数值")
    return value


def _timed(item, *extra):
    """ZIP 里的 *_seconds 字段换回项目内的字段名。"""
    result = {"start": _number(item["start_seconds"]),
              "duration": _number(item["duration_seconds"])}
    for key in extra:
        result[key] = _number(item[key])
    return result


def _pairs(value):
    if not isinstance(value, list):
        raise ValueError("天键连线必须是数组")
    return [list(pair) for pair in value]


def _project_from_document(document):
    """chart.json -> 项目数据（不含封面和音乐）。"""
    sky_notes = []
    for item in document["sky_notes"]:
        if item["kind"] not in ("sky_blue", "sky_white"):
            raise ValueError(f"未知的天键类型：{item['kind']}")
        sky_notes.append({
            "uid": int(item["uid"]), "kind": item["kind"],
            **({"template_path": True} if item.get("template_path") is True else {}),
            **_timed(item, "x_norm", "height"),
        })
    links = document["sky_connections"]
    return {
        **library.new_project(),
        "name": str(document["name"]),
        **library.song_credits(document),
        "bpm": document["bpm"],
        "subdivision": document["subdivision"],
        "duration": document["duration_seconds"],
        "fence_count": document["fence_count"],
        # 早期导出的 ZIP 没有这个字段
        "music_offset_ms": document.get("music_offset_ms", 0),
        "preview_clip": library.preview_clip(document),
        "notes": [{"kind": item["kind"], **_timed(item, "x_norm")}
                  for item in document["notes"]],
        "events": [{"lane": item["lane"],
                    **easing.event_fields(item),
                    **_timed(item, "start_value", "end_value")}
                   for item in document["events"]],
        "sky_notes": sky_notes,
        "sky_links": _pairs(links["manual"]),
        "sky_auto_links": _pairs(links["automatic"]),
        "sky_blocked_links": _pairs(links["blocked"]),
    }


def import_chart_zip(source):
    """导入一个谱面 ZIP，返回 (新项目文件夹, 项目名称)。"""
    try:
        with zipfile.ZipFile(source) as archive, \
                tempfile.TemporaryDirectory() as temp:
            prefix = _find_chart(archive)
            info = _entry(archive, prefix + chart_export.CHART_JSON_NAME,
                          MAX_CHART_BYTES)
            document = json.loads(archive.read(info).decode("utf-8-sig"))
            if (not isinstance(document, dict)
                    or document.get("format") != chart_export.FORMAT_NAME):
                raise ChartImportError("chart.json 不是本编辑器的谱面格式。")
            if document.get("format_version") != chart_export.FORMAT_VERSION:
                raise ChartImportError(
                    "不支持的谱面格式版本："
                    f"{document.get('format_version')}")

            data = _project_from_document(document)
            for kind, key, _stem, _label, suffixes in chart_export.ASSET_RULES:
                data[key] = _extract_asset(
                    archive, prefix, document, kind, suffixes, Path(temp))

            folder = library.save_project(None, data)
            try:
                library.load_project(folder)  # 用读取时的规则再检查一遍
            except (OSError, ValueError, TypeError):
                shutil.rmtree(folder, ignore_errors=True)
                raise
            return folder, data["name"]
    except zipfile.BadZipFile as error:
        raise ChartImportError("文件不是有效的 ZIP，或已经损坏。") from error
    except (KeyError, TypeError, ValueError, OverflowError,
            AttributeError, RecursionError) as error:
        raise ChartImportError(f"谱面数据不完整或格式有误：{error}") from error
    except (RuntimeError, NotImplementedError, zlib.error,
            lzma.LZMAError, EOFError) as error:
        raise ChartImportError(
            f"无法解压（可能已加密或损坏）：{error}") from error
    except OSError as error:
        raise ChartImportError(f"读写文件失败：{error}") from error

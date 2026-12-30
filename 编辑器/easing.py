"""事件条的归一化缓动。与 Godot 的 event_easing.gd 使用相同的模板名和公式。"""

import math
from functools import lru_cache


FAMILIES = {
    "sine": "正弦", "quad": "二次", "cubic": "三次", "quart": "四次",
    "quint": "五次", "expo": "指数", "circ": "圆弧", "bounce": "弹跳",
}
DIRECTIONS = {"in": "缓入", "out": "缓出", "in_out": "缓入缓出"}
# 直线沿用旧谱面的默认行为，不占用 25 个缓动模板的名额。
PRESETS = {
    f"{family}_{direction}": name + label
    for family, name in FAMILIES.items()
    for direction, label in DIRECTIONS.items()
}
PRESETS["smoothstep"] = "平滑过渡"
MAX_POINTS = 32
EVENT_RANGES = {"speed": (-100.0, 100.0), "rotate": (-360.0, 360.0)}


def normalize(key):
    return key if isinstance(key, str) and (key in PRESETS or key == "custom") else "linear"


def control_points(item):
    """控制点只记录事件内的时间比例和实际数值。固定端点始终取自原事件。"""
    points = item.get("control_points")
    if not isinstance(points, (list, tuple)) or len(points) > MAX_POINTS:
        return ()
    low, high = EVENT_RANGES.get(item.get("lane"), (-360.0, 360.0))
    result = []
    last = 0.0
    for pair in points:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            return ()
        t, value = pair
        if (type(t) not in (int, float) or type(value) not in (int, float)
                or not (t - last >= 0.000001 and t <= 0.999999) or not low <= value <= high):
            return ()
        result.append((t, value))
        last = t
    return tuple(result)


def event_fields(item):
    """直线事件沿用旧文件结构，仅自定义曲线保存内部控制点。"""
    key = normalize(item.get("easing"))
    if key == "custom":
        return {"easing": key, "control_points": [list(p) for p in control_points(item)]}
    return {} if key == "linear" else {"easing": key}


@lru_cache(maxsize=512)
def segments(start, end, points):
    """分段三次 Hermite 插值。各段共享切线，拐弯处切线为零，防止超出相邻点的范围。"""
    knots = ((0.0, start), *points, (1.0, end))
    slopes = [(v1 - v0) / (t1 - t0)
              for (t0, v0), (t1, v1) in zip(knots, knots[1:])]
    tangents = [slopes[0]]
    for left, right in zip(slopes, slopes[1:]):
        tangents.append(2 * left * right / (left + right) if left * right > 0 else 0.0)
    tangents.append(slopes[-1])
    pieces = []
    for i, ((t0, v0), (t1, v1)) in enumerate(zip(knots, knots[1:])):
        h = t1 - t0
        m0, m1 = tangents[i] * h, tangents[i + 1] * h
        pieces.append((t0, t1, v0, v1, m0, m1))
    return tuple(pieces)


def event_value(item, t):
    start, end = item["start_value"], item["end_value"]
    if t <= 0 or t >= 1:
        return start if t <= 0 else end
    if item.get("easing") == "custom":
        for t0, t1, v0, v1, m0, m1 in segments(start, end, control_points(item)):
            if t <= t1:
                u = (t - t0) / (t1 - t0)
                return (v0 + (v1 - v0) * u * u * (3 - 2 * u)
                        + u * (1 - u) * ((1 - u) * m0 - u * m1))
    return start + (end - start) * progress(item.get("easing"), t)


def _ease_in(family, t):
    if family == "sine":
        return 1 - math.cos(math.pi * t / 2)
    if family == "quad":
        return t * t
    if family == "cubic":
        return t ** 3
    if family == "quart":
        return t ** 4
    if family == "quint":
        return t ** 5
    if family == "expo":
        # 去除标准指数缓动在起点处的小跳变。
        return (2 ** (10 * t) - 1) / 1023
    if family == "circ":
        return 1 - math.sqrt(1 - t * t)
    # 弹跳缓入：按 1、2、4、8 的宽度拼接抛物线，最后一段在顶点结束。
    x = t * 11
    width = 1 if x < 1 else 2 if x < 3 else 4 if x < 7 else 8
    offset = x - (width - 1)
    return offset * (width - offset) / 16


def progress(key, t):
    """时间比例 → 数值变化比例。所有曲线的端点精确为 0 和 1。"""
    if t <= 0 or t >= 1:
        return 0.0 if t <= 0 else 1.0
    key = normalize(key)
    if key in ("linear", "custom"):
        return t
    if key == "smoothstep":
        return t * t * (3 - 2 * t)
    family, _, direction = key.partition("_")
    if direction == "in":
        return _ease_in(family, t)
    if direction == "out":
        return 1 - _ease_in(family, 1 - t)
    if t <= 0.5:
        return _ease_in(family, 2 * t) / 2
    return 1 - _ease_in(family, 2 - 2 * t) / 2

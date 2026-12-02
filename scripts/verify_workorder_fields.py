"""Compute two work-order fields from explicitly identified source measurements."""
from datetime import datetime, timedelta
import re

from assistant_app.backend.pixel_geometry import reflect_pixel


def read_point_excerpt(work_order, excerpt):
    """Read one exported pixel point copied verbatim from the work order."""
    if not isinstance(excerpt, str) or not 1 <= len(excerpt) <= 90 or work_order.count(excerpt) != 1:
        raise ValueError("The coordinate excerpt must occur exactly once in the work order")
    point = excerpt.strip()
    for left, right in (("(", ")"), ("（", "）"), ("[", "]")):
        if point.startswith(left) and point.endswith(right):
            pair = re.fullmatch(r"\s*([0-9]+)\s*[,，、]\s*([0-9]+)\s*", point[1:-1])
            if pair:
                return tuple(map(int, pair.groups()))
            point = point[1:-1].strip()
            break
    x_label = r"(?:横坐标|列号|列|x|u)\s*[=:：]?\s*"
    y_label = r"(?:纵坐标|行号|行|y|v)\s*[=:：]?\s*"
    sep = r"\s*[,，、；;]\s*"
    for first, second, reverse in ((x_label, y_label, False), (y_label, x_label, True)):
        match = re.fullmatch(first + r"([0-9]+)" + sep + second + r"([0-9]+)", point, re.I)
        if match:
            a, b = map(int, match.groups())
            # A quoted suffix must include the full final number in the source.
            tail = work_order[work_order.index(excerpt) + len(excerpt):]
            if excerpt[-1].isdigit() and tail[:1].isdigit():
                break
            return (b, a) if reverse else (a, b)
    raise ValueError("Use a labelled pixel pair or a parenthesized (x,y) pair")


def compute_fields(kind, fields):
    """Return calculated fields. Invalid or absent source fields require review."""
    if kind == "camera_clock":
        required = {"camera_time", "station_minus_camera_seconds", "window_start", "window_end"}
        if set(fields) != required:
            raise ValueError("Clock source fields are incomplete or unexpected")
        offset = fields["station_minus_camera_seconds"]
        if type(offset) is not int or abs(offset) > 86_400:
            raise ValueError("Clock offset must be a signed integer in seconds within one day")
        fmt = "%Y-%m-%d %H:%M:%S"
        camera, start, end = (datetime.strptime(fields[k], fmt) for k in
                              ("camera_time", "window_start", "window_end"))
        if end < start:
            raise ValueError("Window end precedes start")
        station = camera + timedelta(seconds=offset)
        return {"station_time": station.strftime(fmt), "in_window": start <= station <= end}

    if kind == "image_flip":
        if set(fields) != {"width", "height", "origin", "axis", "x", "y"}:
            raise ValueError("Image source fields are incomplete or unexpected")
        width, height, origin, x, y = (fields[k] for k in ("width", "height", "origin", "x", "y"))
        if any(type(n) is not int for n in (width, height, origin, x, y)):
            raise ValueError("Pixel geometry requires integers")
        if origin not in (0, 1) or not (origin <= x < origin + width and origin <= y < origin + height):
            raise ValueError("Coordinate outside the declared image")
        axis = fields["axis"]
        if axis not in ("x", "y"):
            raise ValueError("Specify the coordinate that changes on reflection")
        if axis == "x":
            x = reflect_pixel(width, origin, x)
        else:
            y = reflect_pixel(height, origin, y)
        return {"source_x": x, "source_y": y}
    raise ValueError(f"Unknown work order type: {kind}")

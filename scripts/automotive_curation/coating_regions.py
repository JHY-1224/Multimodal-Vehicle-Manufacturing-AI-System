"""Create unmarked industrial surface crops and preserve publisher box coordinates."""
import hashlib
import math
from pathlib import Path


def geometry(image, label, seed):
    width, height = image.size
    boxes = []
    for line in label.splitlines():
        kind, x, y, w, h = map(float, line.split())
        if kind not in (0, 1) or not (0 <= x <= 1 and 0 <= y <= 1 and 0 < w <= 1 and 0 < h <= 1):
            raise ValueError('Invalid publisher box')
        box = [max(0, math.floor((x - w / 2) * width)), max(0, math.floor((y - h / 2) * height)),
               min(width, math.ceil((x + w / 2) * width)), min(height, math.ceil((y + h / 2) * height))]
        if box[2] <= box[0] or box[3] <= box[1]:
            raise ValueError('Empty pixel box')
        boxes.append((int(kind), box))
    bits = hashlib.sha256(seed.encode()).digest()
    if boxes:
        _, (left, top, right, bottom) = min(boxes, key=lambda item: (
            item[0], -(item[1][2] - item[1][0]) * (item[1][3] - item[1][1])))
        side = min(width, height, max(480, 2 * max(right - left, bottom - top)))
        x = left - int((side - (right - left)) * (.12 + .76 * bits[0] / 255))
        y = top - int((side - (bottom - top)) * (.12 + .76 * bits[1] / 255))
    else:
        side = min(480, width, height)
        x, y = (width - side) * bits[0] // 255, (height - side) * bits[1] // 255
    x, y = max(0, min(x, width - side)), max(0, min(y, height - side))
    bounds = (x, y, x + side, y + side)
    visible = []
    for kind, (left, top, right, bottom) in boxes:
        clipped = [max(x, left), max(y, top), min(x + side, right), min(y + side, bottom)]
        if clipped[0] < clipped[2] and clipped[1] < clipped[3]:
            visible.append(dict(box_class=kind, crop_xyxy=[clipped[0] - x, clipped[1] - y,
                                                          clipped[2] - x, clipped[3] - y]))
    return bounds, visible


def load_crop(source, filename):
    from PIL import Image
    entry = Path(filename)
    if entry.name != filename:
        raise ValueError('Invalid member basename')
    raw = source / 'images' / entry
    label = source / 'labels' / entry.with_suffix('.txt')
    with Image.open(raw) as image:
        bounds, boxes = geometry(image, label.read_text(), filename)
        crop = image.crop(bounds).convert('RGB')
    return crop, bounds, boxes

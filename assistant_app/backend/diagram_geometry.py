"""Geometry check for diagrams with blue outlined nodes and green chevrons."""
from io import BytesIO
from math import hypot
import re

from PIL import Image, ImageDraw


def _groups(points):
    groups = []
    while points:
        pending = [points.pop()]
        group = []
        while pending:
            x, y = point = pending.pop()
            group.append(point)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    neighbor = (x + dx, y + dy)
                    if neighbor in points:
                        points.remove(neighbor)
                        pending.append(neighbor)
        groups.append(group)
    return groups


def _box(points):
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def _center(box):
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _span(points, dx, dy):
    plane = [(x * dx + y * dy, -x * dy + y * dx) for x, y in points]
    low = min(point[0] for point in plane)
    high = max(point[0] for point in plane)
    band = (high - low) * .30
    rear = [side for axial, side in plane if axial <= low + band]
    front = [side for axial, side in plane if axial >= high - band]
    return max(rear) - min(rear), max(front) - min(front)


def checked_diagram(raw):
    """Return only independently supported node boxes and directed edges.

    Low confidence cases retain the regular visual inspection path. The
    color/shape checks describe one common presentation style, not all arrows.
    """
    with Image.open(BytesIO(raw)) as source:
        if not (300 <= source.width <= 1100 and 200 <= source.height <= 850):
            return None
        width, height = source.size
        pixels = source.convert('HSV').get_flattened_data()
    green, blue = set(), set()
    other_colors = 0
    for index, (hue, saturation, value) in enumerate(pixels):
        if saturation < 95 or value < 75:
            continue
        point = (index % width, index // width)
        if 32 <= hue <= 105:
            green.add(point)
        elif 126 <= hue <= 209:
            blue.add(point)
        else:
            other_colors += 1
    if other_colors > 60 or not 100 <= len(green) <= 7000 or not 400 <= len(blue) <= 24000:
        return None

    nodes = []
    for points in _groups(blue):
        if len(points) < 70:
            continue
        box = _box(points)
        w, h = box[2] - box[0], box[3] - box[1]
        if w < width * .075 or h < height * .055 or not 1.35 <= w / h <= 4.2:
            return None
        if not .015 <= len(points) / (w * h) <= .23:
            return None
        nodes.append(box)
    if not 3 <= len(nodes) <= 12:
        return None
    nodes.sort(key=lambda box: (round(_center(box)[1] / 12), _center(box)[0]))
    positions = {f'N{i}': _center(box) for i, box in enumerate(nodes, 1)}

    parts = [points for points in _groups(green) if len(points) > 12]
    boxes = [_box(group) for group in parts]
    if not 4 <= len(parts) <= 40 or any(len(p) > 500 for p in parts):
        return None
    centers = [_center(box) for box in boxes]
    radius = max(max(b[2] - b[0], b[3] - b[1]) for b in boxes) * 1.45
    # Form clusters of nearby chevrons. Each cluster must be a consistently
    # spaced row with the larger tail opening on the same side of every mark.
    remaining = set(range(len(parts)))
    edges = {}
    while remaining:
        cluster = [remaining.pop()]
        for member in cluster:
            nearby = {i for i in remaining if hypot(centers[i][0] - centers[member][0],
                                                   centers[i][1] - centers[member][1]) <= radius}
            cluster.extend(sorted(nearby))
            remaining -= nearby
        if not 2 <= len(cluster) <= 4:
            return None
        ordered = sorted((centers[i] for i in cluster))
        ax, ay = ordered[0]
        bx, by = ordered[-1]
        length = hypot(bx - ax, by - ay)
        if length < 3:
            return None
        dx, dy = (bx - ax) / length, (by - ay) / length
        if any(abs((x - ax) * dy - (y - ay) * dx) > 2 for x, y in ordered):
            return None
        spans = [_span(parts[i], dx, dy) for i in cluster]
        if all(back > front * 1.23 for back, front in spans):
            pass
        elif all(front > back * 1.23 for back, front in spans):
            dx, dy = -dx, -dy
        else:
            return None
        mx, my = (ax + bx) / 2, (ay + by) / 2
        forward, backward = [], []
        for ident, (x, y) in positions.items():
            distance = hypot(x - mx, y - my)
            projection = (x - mx) * dx + (y - my) * dy
            if abs(projection) <= max(.70 * distance, 10):
                continue
            (forward if projection > 0 else backward).append((distance, ident))
        if not (forward and backward):
            return None
        link = (min(backward)[1], min(forward)[1])
        if link in edges:
            return None
        horizontal = '向右' if dx > .32 else '向左' if dx < -.32 else ''
        vertical = '向下' if dy > .32 else '向上' if dy < -.32 else ''
        edges[link] = (horizontal+vertical).replace('向右向','右').replace('向左向','左')
    if set(positions) != {node for edge in edges for node in edge}:
        return None
    return {'nodes': {name:list(box) for name,box in zip(positions,nodes,strict=True)},
            'edges': [(start, end, direction) for (start, end), direction in sorted(edges.items())]}


def diagram_transcription(topology, fields):
    labels = {}
    for field in fields:
        name, value = field['label'], field['value_text']
        if name in topology['nodes'] and field['status'] == 'readable' and value:
            if name in labels or not re.fullmatch(r'[\w\u3400-\u9fff（）() /·-]{1,48}', value):
                return None
            labels[name] = value
    if labels.keys() != topology['nodes'].keys() or len(set(labels.values())) != len(labels):
        return None

    edges = topology['edges']
    outgoing = {start:end for start,end,_ in edges}
    incoming = {end:start for start,end,_ in edges}
    starts = labels.keys() - incoming.keys()
    ends = labels.keys() - outgoing.keys()
    path = []
    if len(starts) == 1 and len(outgoing) == len(incoming) == len(edges) == len(labels) - 1:
        node = next(iter(starts))
        while node not in path:
            path.append(node)
            if node not in outgoing:
                break
            node = outgoing[node]
    lines = ['**按原图可见的箭头**']
    if len(path) == len(labels):
        lines.append(' → '.join(labels[node] for node in path))
    lines.extend(f'- {labels[start]} → {labels[end]}（{direction}）' for start,end,direction in edges)
    if ends:
        terminal = '、'.join(labels[node] for node in labels if node in ends)
        lines.append(f'{terminal}之后没有同样的绿色箭头继续连接。')
    return '\n\n'.join(lines)


def diagram_label_image(raw, nodes):
    with Image.open(BytesIO(raw)) as source:
        panel = source.convert('RGB')
    draw = ImageDraw.Draw(panel)
    for label, (x, y, _, _) in nodes.items():
        draw.rectangle((x + 4, y + 4, x + 30, y + 20), fill='#eff2f6')
        draw.text((x + 7, y + 6), label, fill='#132e48')
    with BytesIO() as output:
        panel.save(output, format='PNG')
        return output.getvalue()

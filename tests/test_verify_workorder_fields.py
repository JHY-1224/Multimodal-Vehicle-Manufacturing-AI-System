import pytest

from scripts.verify_workorder_fields import compute_fields, read_point_excerpt


@pytest.mark.parametrize(("origin", "y", "expected"), [(0, 0, 6), (0, 6, 0), (1, 1, 7), (1, 7, 1)])
def test_vertical_flip_uses_declared_origin(origin, y, expected):
    assert compute_fields("image_flip", dict(width=9, height=7, origin=origin, x=4, y=y, axis="y")) == {
        "source_x": 4, "source_y": expected}


def test_clock_crosses_day_and_includes_window_edge():
    fields = dict(camera_time="2025-01-01 00:00:02", station_minus_camera_seconds=-3,
                  window_start="2024-12-31 23:59:58", window_end="2024-12-31 23:59:59")
    assert compute_fields("camera_clock", fields) == {"station_time": fields["window_end"], "in_window": True}
    with pytest.raises(ValueError):
        compute_fields("camera_clock", {**fields, "station_minus_camera_seconds": True})


def test_invalid_geometry_does_not_guess_coordinates():
    with pytest.raises(ValueError):
        compute_fields("image_flip", dict(width=8, height=6, x=8, y=0, axis="x", origin=0))


@pytest.mark.parametrize(("excerpt", "point"), [
    ("横坐标74、纵坐标61", (74, 61)), ("（17，8）", (17, 8)),
    ("行号=22；列号=7", (7, 22)), ("[x=4,y=9]", (4, 9))])
def test_point_is_copied_from_the_source(excerpt, point):
    assert read_point_excerpt("导出点" + excerpt + "。", excerpt) == point


@pytest.mark.parametrize(("source", "quote"), [
    ("原点(4,7)，导出(5,9)", "(6,9)"), ("(3,8) 和 (3,8)", "(3,8)"),
    ("导出x=4,y=19", "x=4,y=1"), ("读数12,45", "2,4")])
def test_untraceable_or_partial_excerpts_require_review(source, quote):
    with pytest.raises(ValueError):
        read_point_excerpt(source, quote)

"""Round-trip tests for the stdlib-only screenshot shrinker.

The script is a developer helper (no app code imports it), but it decodes PNG
by hand, so a silent regression would waste a debugging session on the phone.
These tests generate a PNG with the script's own encoder and read it back.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "png_shrink.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("png_shrink", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


png = load()


def _image(rows: int, cols: int) -> list[bytearray]:
    """A deterministic RGBA image: red channel = x, green = y, blue = 7."""

    out = []
    for y in range(rows):
        row = bytearray()
        for x in range(cols):
            row += bytes((x * 10 % 256, y * 10 % 256, 7, 255))
        out.append(row)
    return out


def test_read_png_round_trips_pixels(tmp_path: Path) -> None:
    source = tmp_path / "in.png"
    png.write_png(source, 3, 2, _image(2, 3))

    width, height, raw = png.read_png(source)
    assert (width, height) == (3, 2)
    rows = png.unfilter(width, height, raw)
    assert bytes(rows[0][:4]) == bytes((0, 0, 7, 255))
    assert bytes(rows[1][8:12]) == bytes((20, 10, 7, 255))


def test_main_subsamples_and_keeps_corner_pixels(tmp_path: Path) -> None:
    source = tmp_path / "in.png"
    target = tmp_path / "out.png"
    png.write_png(source, 4, 4, _image(4, 4))

    png.main([str(source), str(target), "2"])

    width, height, raw = png.read_png(target)
    assert (width, height) == (2, 2)
    rows = png.unfilter(width, height, raw)
    assert bytes(rows[0][:4]) == bytes((0, 0, 7, 255))
    assert bytes(rows[1][4:8]) == bytes((20, 20, 7, 255))


def test_an_odd_size_subsamples_without_dropping_the_edge(tmp_path: Path) -> None:
    source = tmp_path / "in.png"
    target = tmp_path / "out.png"
    png.write_png(source, 5, 3, _image(3, 5))

    png.main([str(source), str(target), "2"])

    width, height, _raw = png.read_png(target)
    assert (width, height) == (3, 2)

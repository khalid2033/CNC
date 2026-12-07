"""Clean single-stroke vector font for laser engraving labels in RDWorks.

Produces font-independent polylines in millimeter coordinates so labels on
LAYER_LABELS / LAYER_ENGRAVE never rely on AutoCAD SHX or system TrueType fonts.
"""

from __future__ import annotations

import math
from typing import Iterable

# Normalized glyph strokes in a [0.0, 0.65] x [0.0, 1.0] unit cell.
_GLYPHS: dict[str, list[list[tuple[float, float]]]] = {
    "0": [[(0.1, 0.0), (0.5, 0.0), (0.6, 0.15), (0.6, 0.85), (0.5, 1.0), (0.1, 1.0), (0.0, 0.85), (0.0, 0.15), (0.1, 0.0)], [(0.05, 0.15), (0.55, 0.85)]],
    "1": [[(0.15, 0.8), (0.35, 1.0), (0.35, 0.0)], [(0.1, 0.0), (0.6, 0.0)]],
    "2": [[(0.0, 0.8), (0.15, 1.0), (0.45, 1.0), (0.6, 0.85), (0.6, 0.65), (0.0, 0.0), (0.6, 0.0)]],
    "3": [[(0.0, 0.85), (0.15, 1.0), (0.45, 1.0), (0.6, 0.85), (0.6, 0.62), (0.45, 0.5), (0.25, 0.5)], [(0.45, 0.5), (0.6, 0.38), (0.6, 0.15), (0.45, 0.0), (0.15, 0.0), (0.0, 0.15)]],
    "4": [[(0.48, 0.0), (0.48, 1.0), (0.0, 0.32), (0.62, 0.32)]],
    "5": [[(0.58, 1.0), (0.05, 1.0), (0.02, 0.55), (0.45, 0.55), (0.6, 0.4), (0.6, 0.15), (0.45, 0.0), (0.1, 0.0), (0.0, 0.12)]],
    "6": [[(0.55, 0.88), (0.42, 1.0), (0.15, 1.0), (0.0, 0.8), (0.0, 0.15), (0.15, 0.0), (0.45, 0.0), (0.6, 0.15), (0.6, 0.42), (0.45, 0.55), (0.0, 0.55)]],
    "7": [[(0.0, 1.0), (0.6, 1.0), (0.2, 0.0)]],
    "8": [[(0.15, 0.5), (0.02, 0.65), (0.02, 0.85), (0.15, 1.0), (0.45, 1.0), (0.58, 0.85), (0.58, 0.65), (0.45, 0.5), (0.15, 0.5), (0.0, 0.35), (0.0, 0.15), (0.15, 0.0), (0.45, 0.0), (0.6, 0.15), (0.6, 0.35), (0.45, 0.5)]],
    "9": [[(0.6, 0.48), (0.15, 0.48), (0.0, 0.62), (0.0, 0.85), (0.15, 1.0), (0.45, 1.0), (0.6, 0.85), (0.6, 0.18), (0.45, 0.0), (0.15, 0.0), (0.04, 0.1)]],
    "A": [[(0.0, 0.0), (0.3, 1.0), (0.6, 0.0)], [(0.11, 0.35), (0.49, 0.35)]],
    "B": [[(0.0, 0.0), (0.0, 1.0), (0.45, 1.0), (0.58, 0.87), (0.58, 0.62), (0.45, 0.5), (0.0, 0.5)], [(0.45, 0.5), (0.6, 0.38), (0.6, 0.12), (0.45, 0.0), (0.0, 0.0)]],
    "C": [[(0.6, 0.85), (0.45, 1.0), (0.15, 1.0), (0.0, 0.85), (0.0, 0.15), (0.15, 0.0), (0.45, 0.0), (0.6, 0.15)]],
    "D": [[(0.0, 0.0), (0.0, 1.0), (0.4, 1.0), (0.6, 0.8), (0.6, 0.2), (0.4, 0.0), (0.0, 0.0)]],
    "E": [[(0.58, 1.0), (0.0, 1.0), (0.0, 0.0), (0.58, 0.0)], [(0.0, 0.52), (0.45, 0.52)]],
    "F": [[(0.58, 1.0), (0.0, 1.0), (0.0, 0.0)], [(0.0, 0.52), (0.45, 0.52)]],
    "G": [[(0.58, 0.85), (0.45, 1.0), (0.15, 1.0), (0.0, 0.85), (0.0, 0.15), (0.15, 0.0), (0.45, 0.0), (0.6, 0.15), (0.6, 0.45), (0.35, 0.45)]],
    "H": [[(0.0, 0.0), (0.0, 1.0)], [(0.6, 0.0), (0.6, 1.0)], [(0.0, 0.5), (0.6, 0.5)]],
    "I": [[(0.15, 1.0), (0.45, 1.0)], [(0.3, 1.0), (0.3, 0.0)], [(0.15, 0.0), (0.45, 0.0)]],
    "J": [[(0.6, 1.0), (0.6, 0.18), (0.45, 0.0), (0.15, 0.0), (0.0, 0.18)]],
    "K": [[(0.0, 0.0), (0.0, 1.0)], [(0.58, 1.0), (0.0, 0.45), (0.6, 0.0)]],
    "L": [[(0.0, 1.0), (0.0, 0.0), (0.58, 0.0)]],
    "M": [[(0.0, 0.0), (0.0, 1.0), (0.3, 0.45), (0.6, 1.0), (0.6, 0.0)]],
    "N": [[(0.0, 0.0), (0.0, 1.0), (0.6, 0.0), (0.6, 1.0)]],
    "O": [[(0.15, 0.0), (0.45, 0.0), (0.6, 0.15), (0.6, 0.85), (0.45, 1.0), (0.15, 1.0), (0.0, 0.85), (0.0, 0.15), (0.15, 0.0)]],
    "P": [[(0.0, 0.0), (0.0, 1.0), (0.45, 1.0), (0.6, 0.85), (0.6, 0.62), (0.45, 0.48), (0.0, 0.48)]],
    "Q": [[(0.15, 0.0), (0.45, 0.0), (0.6, 0.15), (0.6, 0.85), (0.45, 1.0), (0.15, 1.0), (0.0, 0.85), (0.0, 0.15), (0.15, 0.0)], [(0.35, 0.25), (0.62, -0.05)]],
    "R": [[(0.0, 0.0), (0.0, 1.0), (0.45, 1.0), (0.6, 0.85), (0.6, 0.62), (0.45, 0.48), (0.0, 0.48)], [(0.3, 0.48), (0.6, 0.0)]],
    "S": [[(0.58, 0.88), (0.45, 1.0), (0.15, 1.0), (0.02, 0.88), (0.02, 0.62), (0.15, 0.52), (0.45, 0.48), (0.58, 0.38), (0.58, 0.12), (0.45, 0.0), (0.15, 0.0), (0.0, 0.12)]],
    "T": [[(0.0, 1.0), (0.6, 1.0)], [(0.3, 1.0), (0.3, 0.0)]],
    "U": [[(0.0, 1.0), (0.0, 0.15), (0.15, 0.0), (0.45, 0.0), (0.6, 0.15), (0.6, 1.0)]],
    "V": [[(0.0, 1.0), (0.3, 0.0), (0.6, 1.0)]],
    "W": [[(0.0, 1.0), (0.15, 0.0), (0.3, 0.55), (0.45, 0.0), (0.6, 1.0)]],
    "X": [[(0.0, 0.0), (0.6, 1.0)], [(0.0, 1.0), (0.6, 0.0)]],
    "Y": [[(0.0, 1.0), (0.3, 0.5), (0.6, 1.0)], [(0.3, 0.5), (0.3, 0.0)]],
    "Z": [[(0.0, 1.0), (0.6, 1.0), (0.0, 0.0), (0.6, 0.0)]],
    ".": [[(0.25, 0.0), (0.35, 0.0), (0.35, 0.1), (0.25, 0.1), (0.25, 0.0)]],
    ",": [[(0.32, 0.12), (0.22, -0.05)]],
    ":": [[(0.25, 0.1), (0.35, 0.1), (0.35, 0.2), (0.25, 0.2), (0.25, 0.1)], [(0.25, 0.65), (0.35, 0.65), (0.35, 0.75), (0.25, 0.75), (0.25, 0.65)]],
    "-": [[(0.1, 0.5), (0.5, 0.5)]],
    "_": [[(0.0, 0.0), (0.6, 0.0)]],
    "+": [[(0.1, 0.5), (0.5, 0.5)], [(0.3, 0.3), (0.3, 0.7)]],
    "=": [[(0.08, 0.38), (0.52, 0.38)], [(0.08, 0.62), (0.52, 0.62)]],
    "/": [[(0.05, 0.0), (0.55, 1.0)]],
    "(": [[(0.45, 1.0), (0.25, 0.7), (0.25, 0.3), (0.45, 0.0)]],
    ")": [[(0.15, 1.0), (0.35, 0.7), (0.35, 0.3), (0.15, 0.0)]],
    "*": [[(0.3, 0.25), (0.3, 0.75)], [(0.08, 0.37), (0.52, 0.63)], [(0.08, 0.63), (0.52, 0.37)]],
    "×": [[(0.1, 0.25), (0.5, 0.65)], [(0.1, 0.65), (0.5, 0.25)]],
    " ": [],
}

_GLYPH_WIDTH = 0.60
_CHAR_ADVANCE = 0.85


def measure_text(text: str, height: float = 3.0) -> tuple[float, float]:
    """Return (width_mm, height_mm) for single-line text."""
    if not text:
        return (0.0, height)
    n = len(text)
    width_units = (n - 1) * _CHAR_ADVANCE + _GLYPH_WIDTH
    return (width_units * height, height)


def render_text(
    text: str,
    x: float,
    y: float,
    height: float = 3.0,
    align: str = "left",
    valign: str = "bottom",
    angle_deg: float = 0.0,
) -> list[list[tuple[float, float]]]:
    """Render ASCII/label text into single-stroke polylines in millimeter coordinates.

    Unsupported characters fall back to '-' so output is always clean for laser engraving.
    """
    clean = str(text).upper()
    if not clean:
        return []

    total_w, total_h = measure_text(clean, height)
    if align == "center":
        ox = -total_w / 2.0
    elif align == "right":
        ox = -total_w
    else:
        ox = 0.0

    if valign == "center":
        oy = -total_h / 2.0
    elif valign == "top":
        oy = -total_h
    else:
        oy = 0.0

    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)

    polylines: list[list[tuple[float, float]]] = []
    for idx, ch in enumerate(clean):
        strokes = _GLYPHS.get(ch, _GLYPHS["-"])
        cx = ox + idx * _CHAR_ADVANCE * height
        for stroke in strokes:
            pts: list[tuple[float, float]] = []
            for gx, gy in stroke:
                lx = cx + gx * height
                ly = oy + gy * height
                rx = x + lx * ca - ly * sa
                ry = y + lx * sa + ly * ca
                pts.append((rx, ry))
            if len(pts) >= 2:
                polylines.append(pts)
    return polylines


def write_text_to_dxf_msp(
    msp,
    text: str,
    x: float,
    y: float,
    height: float = 3.0,
    layer: str = "LAYER_LABELS",
    align: str = "left",
    valign: str = "bottom",
    angle_deg: float = 0.0,
) -> int:
    """Write single-stroke vector text directly into an ezdxf modelspace."""
    strokes: Iterable[list[tuple[float, float]]] = render_text(
        text=text,
        x=x,
        y=y,
        height=height,
        align=align,
        valign=valign,
        angle_deg=angle_deg,
    )
    count = 0
    for pts in strokes:
        msp.add_lwpolyline(pts, dxfattribs={"layer": layer, "color": 256})
        count += 1
    return count


_DEFAULT_ARABIC_FONT = r"C:\Windows\Fonts\tahoma.ttf"


def has_arabic(text: str) -> bool:
    """Return True if text contains any Arabic Unicode block character."""
    return any("\u0600" <= ch <= "\u06FF" or "\uFB50" <= ch <= "\uFEFF" for ch in text)


def _shape_arabic_visual(text: str) -> str:
    import arabic_reshaper
    from bidi.algorithm import get_display

    reshaped = arabic_reshaper.reshape(str(text))
    return get_display(reshaped, base_dir="R")


def render_arabic_text(
    text: str,
    x: float,
    y: float,
    height: float = 4.5,
    align: str = "center",
    valign: str = "center",
    angle_deg: float = 0.0,
    font_path: str = _DEFAULT_ARABIC_FONT,
) -> list[list[tuple[float, float]]]:
    """Render Arabic + numeric text into closed vector polylines in millimeter coordinates.

    Uses arabic-reshaper + python-bidi + matplotlib TextPath so RDWorks never relies on
    system fonts or TrueType TEXT entities.
    """
    from pathlib import Path
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextPath

    fp_path = font_path if Path(font_path).exists() else r"C:\Windows\Fonts\arial.ttf"
    prop = FontProperties(fname=fp_path)
    raw = str(text)
    if not raw.strip():
        return []

    # Matplotlib TextPath performs native FreeType/HarfBuzz/BiDi shaping when given logical text.
    # Wrapping with RLE/PDF ensures numbers/words always flow cleanly in RTL visual order.
    shaped_input = f"\u202B{raw}\u202C" if has_arabic(raw) else raw
    tp = TextPath((0.0, 0.0), shaped_input, size=height * 1.15, prop=prop)
    raw_polys = tp.to_polygons()
    if not raw_polys:
        return []

    ext = tp.get_extents()
    xmin, ymin, xmax, ymax = float(ext.xmin), float(ext.ymin), float(ext.xmax), float(ext.ymax)
    w = xmax - xmin
    h = ymax - ymin

    if align == "center":
        ox = -(xmin + xmax) * 0.5
    elif align == "right":
        ox = -xmax
    else:
        ox = -xmin

    if valign == "center":
        oy = -(ymin + ymax) * 0.5
    elif valign == "top":
        oy = -ymax
    else:
        oy = -ymin

    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)

    polylines: list[list[tuple[float, float]]] = []
    for arr in raw_polys:
        if len(arr) < 3:
            continue
        pts: list[tuple[float, float]] = []
        for px, py in arr:
            lx = float(px) + ox
            ly = float(py) + oy
            rx = round(x + lx * ca - ly * sa, 4)
            ry = round(y + lx * sa + ly * ca, 4)
            pts.append((rx, ry))
        if math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) > 1e-4:
            pts.append(pts[0])
        else:
            pts[-1] = pts[0]
        if len(pts) >= 4:
            polylines.append(pts)
    return polylines


def render_smart_label(
    text: str,
    x: float,
    y: float,
    height: float = 4.5,
    align: str = "center",
    valign: str = "center",
    angle_deg: float = 0.0,
) -> list[list[tuple[float, float]]]:
    """Automatically choose vector Arabic outlines or single-stroke ASCII strokes."""
    if has_arabic(text):
        return render_arabic_text(text=text, x=x, y=y, height=height, align=align, valign=valign, angle_deg=angle_deg)
    return render_text(text=text, x=x, y=y, height=height, align=align, valign=valign, angle_deg=angle_deg)

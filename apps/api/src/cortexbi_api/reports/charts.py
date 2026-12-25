"""Line charts for reports: one geometry, drawn as inline SVG (HTML) and with fpdf2 (PDF)."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

from .model import Chart, compact

LINE = "#0e7490"
GRID = "#d5dde5"
INK = "#5b6b7b"


@dataclass(frozen=True)
class Geometry:
    width: float
    height: float
    points: tuple[tuple[float, float], ...]
    low: str
    high: str
    first: str
    last: str
    # Where the plot sits inside the box (left room for the value labels).
    left: float
    top: float
    bottom: float


def geometry(
    chart: Chart, width: float, height: float, *, left: float = 46, pad: float = 8, axis: float = 18
) -> Geometry:
    """``axis`` is the room under the plot for the first and last period labels."""
    values = chart.values
    lo, hi = min(values), max(values)
    if hi == lo:  # a flat line sits in the middle
        lo, hi = lo - 1, hi + 1
    top, bottom = pad, height - axis
    span_x = (width - left - pad) / max(len(values) - 1, 1)
    points = tuple(
        (left + i * span_x, bottom - (v - lo) / (hi - lo) * (bottom - top)) for i, v in enumerate(values)
    )
    return Geometry(
        width,
        height,
        points,
        compact(min(values), money=chart.money),
        compact(max(values), money=chart.money),
        chart.labels[0],
        chart.labels[-1],
        left,
        top,
        bottom,
    )


def svg(chart: Chart, width: int = 640, height: int = 180) -> str:
    """A self-contained SVG (no scripts, no external references), with a text alternative."""
    g = geometry(chart, width, height)
    path = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(g.points))
    end_x, end_y = g.points[-1]
    label = escape(
        f"{chart.title}: from {compact(chart.values[0], money=chart.money)} in {g.first} "
        f"to {compact(chart.values[-1], money=chart.money)} in {g.last}, "
        f"lowest {g.low}, highest {g.high}."
    )
    font = 'font-family="Segoe UI,Helvetica,Arial,sans-serif" font-size="11"'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{label}" '
        f'style="width:100%;height:auto;max-width:{width}px">'
        f'<line x1="{g.left}" y1="{g.top}" x2="{width - 8}" y2="{g.top}" stroke="{GRID}" stroke-dasharray="3 3"/>'
        f'<line x1="{g.left}" y1="{g.bottom}" x2="{width - 8}" y2="{g.bottom}" stroke="{GRID}"/>'
        f'<text x="{g.left - 6}" y="{g.top + 4}" text-anchor="end" fill="{INK}" {font}>{escape(g.high)}</text>'
        f'<text x="{g.left - 6}" y="{g.bottom + 4}" text-anchor="end" fill="{INK}" {font}>{escape(g.low)}</text>'
        f'<text x="{g.left}" y="{height - 3}" fill="{INK}" {font}>{escape(g.first)}</text>'
        f'<text x="{width - 8}" y="{height - 3}" text-anchor="end" fill="{INK}" {font}>{escape(g.last)}</text>'
        f'<path d="{path}" fill="none" stroke="{LINE}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
        f'<circle cx="{end_x:.1f}" cy="{end_y:.1f}" r="4" fill="{LINE}" stroke="#ffffff" stroke-width="2"/>'
        "</svg>"
    )

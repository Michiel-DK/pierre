"""Render canary/metrics.jsonl as an SVG: pass count and cost per turn (p50) by run.

No model call, standard library only. `python scripts/analysis/canary_chart.py` rewrites canary/series.svg.
The traffic is a scheduled canary of 5 held-out cases (k = 1), not users.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
METRICS = ROOT / "canary" / "metrics.jsonl"
OUT = ROOT / "canary" / "series.svg"

W, PANEL_H, LEFT, RIGHT, TOP = 720, 150, 56, 16, 28


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _panel(rows, y0, title, values, vmin, vmax, ticks, fmt, bars):
    n = len(rows)
    pw = W - LEFT - RIGHT
    step = pw / n
    h = PANEL_H - 40

    def y(v):
        return y0 + 20 + h - (v - vmin) / (vmax - vmin) * h

    out = [f'<text x="{LEFT}" y="{y0 + 12}" font-size="12" font-weight="600">{title}</text>']
    for t in ticks:
        out.append(f'<line x1="{LEFT}" x2="{W - RIGHT}" y1="{y(t):.1f}" y2="{y(t):.1f}" stroke="#ddd"/>')
        out.append(f'<text x="{LEFT - 6}" y="{y(t) + 4:.1f}" font-size="10" text-anchor="end">{fmt(t)}</text>')
    pts = []
    for i, v in enumerate(values):
        x = LEFT + step * (i + 0.5)
        if bars:
            out.append(f'<rect x="{x - step * 0.3:.1f}" y="{y(v):.1f}" width="{step * 0.6:.1f}" '
                       f'height="{y(vmin) - y(v):.1f}" fill="#3b6ea5"><title>{rows[i]["date"]}: {fmt(v)}</title></rect>')
        else:
            pts.append(f"{x:.1f},{y(v):.1f}")
            out.append(f'<circle cx="{x:.1f}" cy="{y(v):.1f}" r="3" fill="#3b6ea5"><title>{rows[i]["date"]}: {fmt(v)}</title></circle>')
    if pts:
        out.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="#3b6ea5" stroke-width="1.5"/>')
    return out


def render(rows: list[dict]) -> str:
    n = len(rows)
    pw = W - LEFT - RIGHT
    step = pw / n
    H = TOP + 2 * PANEL_H + 40
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
           f'font-family="sans-serif" role="img" aria-label="Canary series: pass count and cost per turn by run">']
    out.append(f'<text x="{LEFT}" y="16" font-size="12">Scheduled canary, {n} runs, {rows[0]["date"]} to {rows[-1]["date"]} '
               f'(5 held-out cases, k = 1; not users)</text>')
    passes = [r["pass_count"] for r in rows]
    out += _panel(rows, TOP, "Cases passed of 5", passes, 0, 5, [0, 1, 2, 3, 4, 5], lambda v: f"{v:g}", True)
    costs = [r["cost_per_turn_usd_p50"] for r in rows]
    hi = max(costs) * 1.15
    out += _panel(rows, TOP + PANEL_H, "Cost per turn, p50 (USD, list prices)", costs, 0, hi,
                  [0, hi / 2, hi], lambda v: f"{v:.3f}", False)
    base = TOP + 2 * PANEL_H + 12
    for i, r in enumerate(rows):
        x = LEFT + step * (i + 0.5)
        out.append(f'<text x="{x:.1f}" y="{base}" font-size="9" text-anchor="end" '
                   f'transform="rotate(-45 {x:.1f} {base})">{r["date"][5:]}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main() -> int:
    rows = load(METRICS)
    if not rows:
        print("no rows", file=sys.stderr)
        return 1
    OUT.write_text(render(rows))
    print(f"wrote {OUT.relative_to(ROOT)} from {len(rows)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

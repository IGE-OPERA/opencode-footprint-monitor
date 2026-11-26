#!/usr/bin/env python3
"""Plot cumulative token use, cost, energy and GWP over time.

Reads the CSV produced by `compute_footprint.py` and writes a PNG figure
with four stacked panels sharing a time axis: cumulative tokens (stacked
by category), cost, energy and GWP.

By default all sessions are plotted cumulatively; use --session ID to
restrict the plot to a single session.

Usage:
    uv run --extra plot scripts/plot_timeline.py [--footprint PATH] [--out PATH]
        [--dpi N] [--session ID|all] [--until DATE]
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FOOTPRINT = REPO_ROOT / "data" / "footprint.csv"
DEFAULT_OUT = REPO_ROOT / "data" / "footprint_timeline.png"

TOKEN_CATEGORIES = [
    ("input", "tokens_input", "#4C72B0"),
    ("cache read", "tokens_cache_read", "#55A868"),
    ("cache write", "tokens_cache_write", "#8172B2"),
    ("generated", "tokens_generated", "#C44E52"),
]

CAR_GCO2_PER_KM = 120.0


def fmt_tokens(value: float) -> str:
    if value >= 1_000_000:
        return f"{value / 1_000_000:.0f}M"
    if value >= 1_000:
        return f"{value / 1_000:.0f}K"
    return f"{value:.0f}"


def to_float(value) -> float:
    return float(value) if value else 0.0


def session_listing(modeled: list[dict]) -> str:
    """One-line listing of session IDs and modeled request counts, for errors."""
    counts = Counter(r["session_id"] for r in modeled)
    return ", ".join(f"{sid} ({n} req)" for sid, n in sorted(counts.items()))


def load_rows(path: Path, session: str, until: str | None) -> list[dict]:
    with path.open(newline="") as fd:
        rows = list(csv.DictReader(fd))
    modeled = [r for r in rows if r["status"] == "modeled"]
    if session == "all":
        rows = modeled
    else:
        rows = [r for r in modeled if r["session_id"] == session]
        if not rows:
            listing = session_listing(modeled) or "none"
            raise ValueError(
                f"no rows for session {session!r}; available: {listing}"
            )
    if until:
        rows = [r for r in rows if r["ts"][:10] <= until]
        if not rows:
            raise ValueError(f"no rows on or before {until!r}")
    rows.sort(key=lambda r: r["ts"])
    return rows


def cumulative(values: list[float]) -> list[float]:
    out = []
    total = 0.0
    for v in values:
        total += v
        out.append(total)
    return out


def bound_series(rows: list[dict], base: str, bound: str) -> list[float]:
    return cumulative([to_float(r.get(f"{base}_{bound}")) for r in rows])


def plot(rows: list[dict], out: Path, dpi: int, session: str) -> None:
    times = [datetime.fromisoformat(r["ts"]) for r in rows]

    fig, axes = plt.subplots(
        4, 1, figsize=(10, 10), sharex=True, constrained_layout=True
    )
    fig.suptitle(
        f"Cumulative LLM footprint — session {session}"
        if session != "all"
        else "Cumulative LLM footprint — all sessions",
        fontsize=13,
    )

    # --- Tokens (stacked by category) --------------------------------------
    ax = axes[0]
    stacks = []
    labels = []
    colors = []
    for label, column, color in TOKEN_CATEGORIES:
        stacks.append(cumulative([to_float(r[column]) for r in rows]))
        labels.append(label)
        colors.append(color)
    ax.stackplot(times, *stacks, labels=labels, colors=colors, alpha=0.9)
    total_tokens = sum(s[-1] for s in stacks)
    ax.set_ylabel("Tokens")
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: fmt_tokens(v)))
    ax.legend(loc="upper left", fontsize=8, framealpha=0.9)
    ax.grid(True, alpha=0.3)
    ax.annotate(
        f"{fmt_tokens(total_tokens)} total",
        xy=(1, 1),
        xycoords="axes fraction",
        xytext=(-5, -14),
        textcoords="offset points",
        ha="right",
        fontsize=8,
    )

    # --- Cost ---------------------------------------------------------------
    ax = axes[1]
    cost = cumulative([to_float(r["cost_usd"]) for r in rows])
    ax.plot(times, cost, color="#DD8452")
    ax.fill_between(times, 0, cost, color="#DD8452", alpha=0.15)
    ax.set_ylabel("Cost (USD)")
    ax.grid(True, alpha=0.3)
    ax.annotate(
        f"${cost[-1]:,.2f}",
        xy=(1, 1),
        xycoords="axes fraction",
        xytext=(-5, -14),
        textcoords="offset points",
        ha="right",
        fontsize=8,
    )

    # --- Energy / GWP: midpoint line + min-max band --------------------------
    for ax, base, unit, scale, color in (
        (axes[2], "energy_kwh", "kWh", 1.0, "#4C72B0"),
        (axes[3], "gwp_kgco2eq", "gCO2eq", 1000.0, "#55A868"),
    ):
        vmin = [v * scale for v in bound_series(rows, base, "min")]
        vmax = [v * scale for v in bound_series(rows, base, "max")]
        vmid = [(a + b) / 2 for a, b in zip(vmin, vmax)]
        ax.plot(times, vmid, color=color)
        ax.fill_between(times, vmin, vmax, color=color, alpha=0.15, linewidth=0)
        label = "Energy" if base == "energy_kwh" else "GWP"
        ax.set_ylabel(f"{label} ({unit})")
        ax.grid(True, alpha=0.3)
        suffix = (
            f" ≈ {vmid[-1] / CAR_GCO2_PER_KM:.1f} km by car"
            if base == "gwp_kgco2eq"
            else ""
        )
        ax.annotate(
            f"{vmid[-1]:,.2f} {unit}{suffix}",
            xy=(1, 1),
            xycoords="axes fraction",
            xytext=(-5, -14),
            textcoords="offset points",
            ha="right",
            fontsize=8,
        )

    axes[-1].set_xlabel("Time (UTC)")

    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=dpi)
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--footprint", type=Path, default=DEFAULT_FOOTPRINT)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--dpi", type=int, default=150)
    parser.add_argument("--session", default="all",
                        help="session ID to plot, or 'all' (default: all)")
    parser.add_argument("--until", metavar="DATE",
                        help="only plot requests up to this date, inclusive (YYYY-MM-DD)")
    args = parser.parse_args()

    if not args.footprint.exists():
        print(f"error: footprint file not found: {args.footprint}", file=sys.stderr)
        print("run scripts/compute_footprint.py first", file=sys.stderr)
        return 1

    try:
        rows = load_rows(args.footprint, args.session, args.until)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if not rows:
        print("error: no modeled requests found", file=sys.stderr)
        return 1

    plot(rows, args.out, args.dpi, args.session)

    n_tokens = sum(
        sum(to_float(r[c]) for _l, c, _col in TOKEN_CATEGORIES) for r in rows
    )
    energy_mid = (bound_series(rows, "energy_kwh", "min")[-1]
                  + bound_series(rows, "energy_kwh", "max")[-1]) / 2
    gwp_mid = (bound_series(rows, "gwp_kgco2eq", "min")[-1]
               + bound_series(rows, "gwp_kgco2eq", "max")[-1]) / 2 * 1000
    print(f"Session {args.session}: {len(rows):,} modeled requests")
    print(f"  tokens:      {n_tokens:,.0f}")
    print(f"  cost:        ${sum(to_float(r['cost_usd']) for r in rows):,.2f}")
    print(f"  energy:      {energy_mid:,.3f} kWh (midpoint)")
    print(f"  gwp:         {gwp_mid:,.1f} gCO2eq (midpoint)")
    print(f"Plot written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

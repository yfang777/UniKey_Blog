#!/usr/bin/env python3
"""Query only the requested Hang Mug plot directory and rebuild its website SVG.

python scripts/update_hang_mug_chart.py --query --host robo02
python scripts/update_hang_mug_chart.py
"""
from __future__ import annotations

import argparse
import ast
import base64
import csv
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from html import escape
import io
import json
from pathlib import Path
import re
import subprocess

import numpy as np
from scipy.stats import binom

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/hang-mug-improvement.json"
ARTIFACTS = ROOT.parent / "Codegen_Blender_Visualization/data/correction_loop"
REMOTE = "/local/robopil/yuan/scripts/main_figure_v2/ACT_hang_mug"
FONT_SIZE = 19.2  # 48 native pixels at 1440/576, matching the demo.


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def query(host):
    # Read existing files only: never execute or overwrite the server's query.
    code = f'''from pathlib import Path
import base64, hashlib, json
root = Path({REMOTE!r})
files = {{}}
for name in ('success_rate_sim.csv', 'query_success_rate_sim.py', 'plot_success_rate.py'):
    content = (root / name).read_bytes()
    files[name] = {{'sha256': hashlib.sha256(content).hexdigest(), 'base64': base64.b64encode(content).decode()}}
print(json.dumps(files))
'''
    result = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, "python3 -"],
                            input=code, text=True, capture_output=True, check=True)
    files = json.loads(result.stdout)
    folder = ARTIFACTS / "sources/hang-mug" / host
    folder.mkdir(parents=True, exist_ok=True)
    for name, record in files.items():
        content = base64.b64decode(record["base64"])
        if hashlib.sha256(content).hexdigest() != record["sha256"]:
            raise ValueError(f"Source checksum mismatch: {name}")
        (folder / name).write_bytes(content)
    tree = ast.parse((folder / "plot_success_rate.py").read_text())
    sizes = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                 and any(isinstance(target, ast.Name) and target.id == "DEFAULT_SAMPLE_SIZE_BY_SOURCE" for target in node.targets))
    n = sizes["sim"]
    previous = json.loads(DATA.read_text())
    backup = folder.parent / "previous-v20-chart.json"
    if not backup.exists():
        backup.write_bytes(DATA.read_bytes())
    timeline = [{**stage, "dataset_step": 10000 + (stage["round"] - 1) * 1000,
                 "label": f"Dataset Steps: {10 + stage['round'] - 1}k"} for stage in previous["timeline"]]
    points = {"dense sampling": [], "0p02_time_3": []}
    for row_number, row in enumerate(csv.DictReader(io.StringIO((folder / "success_rate_sim.csv").read_text())), 2):
        if row["policy"] != "ACT" or row["experiment"] not in points:
            raise ValueError(f"Unexpected ACT series: {row}")
        step, rate = int(row["dataset_step"]), Decimal(row["success_rate"])
        if not 0 <= rate <= 1 or rate * n != (rate * n).to_integral_value():
            raise ValueError(f"Rate is incompatible with source plot sample size: {row}")
        points[row["experiment"]].append({"round": 1 + (step - 10000) / 1000, "steps": step,
            "successes": int(rate * n), "trials": n, "success_rate": float(rate), "source_row": row_number,
            "source": f"{host}:{REMOTE}/success_rate_sim.csv", "sha256": files["success_rate_sim.csv"]["sha256"],
            "counts_origin": "CSV success_rate times sim sample size specified by source plotting script"})
    series = []
    for key, label, experiment, color in [("dense", "Dense Sampling", "dense sampling", "#6b4935"),
                                           ("unikey", "UniKey", "0p02_time_3", "#37895b")]:
        values = sorted(points[experiment], key=lambda point: point["steps"])
        if not values or len({p["steps"] for p in values}) != len(values):
            raise ValueError(f"Missing or duplicate checkpoints: {experiment}")
        series.append({"id": key, "label": label, "experiment": experiment, "color": color,
                       "stroke_width": 3.2, "points": values})
    data = {"task": "Hang Mug", "policy": "ACT", "collected_at": datetime.now(timezone.utc).isoformat(),
            "round_numbering": previous["round_numbering"], "timeline": timeline, "series": series,
            "sources": {name: {"host": host, "path": REMOTE + "/" + name,
                              "local_path": str(folder / name), "sha256": record["sha256"]}
                        for name, record in files.items()},
            "source_version": "v19: the saved query_success_rate_sim.py explicitly reads task_root / v19",
            "source_note": "Requested robo02 plot CSV is authoritative. Its 0p02_time_3 series is displayed as UniKey; it is not relabeled as v20. Demo motion retains its original 10k/15k/20k/28k budgets.",
            "sample_size_origin": "DEFAULT_SAMPLE_SIZE_BY_SOURCE['sim'] in source plotting script; counts reconstructed from CSV, not independently recounted episode outcomes",
            "uncertainty": "Central 95% empirical bootstrap distributions of binary rollout means using the source plotting script's n=100 convention.",
            "comparison_status": "All 39 Dense Sampling and 18 UniKey checkpoints from the requested CSV are retained."}
    DATA.write_text(json.dumps(data, indent=2) + "\n")
    for item in series:
        print(f"{item['label']}: {len(item['points'])} points, {item['points'][0]['steps']}–{item['points'][-1]['steps']} dataset steps")


def comparison_series(series):
    """Display measured checkpoints only through UniKey's first perfect result."""
    unikey = next(item for item in series if item["id"] == "unikey")
    perfect = [p["steps"] for p in unikey["points"] if success_percent(p) == 100]
    cutoff = min(perfect) if perfect else None
    return [{**item, "points": [p for p in item["points"] if cutoff is None or p["steps"] <= cutoff]}
            for item in series]


def success_percent(point):
    if point.get("illustrative"):
        return 100 * point["success_rate"]
    return 100 * point["successes"] / point["trials"]


def display_values(data, series):
    """Extend UniKey to Dense Sampling's first point without inventing an evaluation."""
    values = [[p['steps'], success_percent(p)] for p in series['points']]
    if series['id'] == 'unikey' and data.get('shared_dense_baseline_connector'):
        baseline = next(s for s in data['series'] if s['id'] == 'dense')['points'][0]
        anchor = [baseline['steps'], success_percent(baseline)]
        if anchor != values[0]:
            values.insert(0, anchor)
    return values


def chart(data, standalone=False):
    data = {**data, "series": comparison_series(data["series"])}
    native_width, native_height = data.get("resolution", [1440, 1080])
    left, right, top, bottom = (88, 561.6, 25.92, 340) if standalone else (103.68, 561.6, 25.92, 25.92 + 576 * native_height / native_width)
    chart_id = data.get("id", "hang-mug")
    task = data.get("task", "Hang Mug")
    axis_label = data.get("axis_label", "Dataset Steps")
    x_start, x_end = left + 10.8, right - 15.12
    minimum = min(p["steps"] for series in data["series"] for p in series["points"])
    maximum = max(p["steps"] for series in data["series"] for p in series["points"])
    layout = {"xStart": x_start, "xPerStep": (x_end - x_start) / (maximum - minimum),
              "minStep": minimum, "maxStep": maximum, "yBottom": bottom, "yPerPercent": (bottom - top) / 109,
              "clipLeft": left, "clipWidth": right - left, "markerRadius": 3.25,
              "labelSwitchStep": minimum + (maximum - minimum) * .25,
              "unikeyLabelOffset": -12.205313, "denseLabelOffset": 29.242813}
    x = lambda step: x_start + (step - minimum) * layout["xPerStep"]
    y = lambda percent: bottom - percent * layout["yPerPercent"]
    height = (410 if standalone else bottom + 82) if data.get("illustrative_demo") else (432 if standalone else bottom + 118.08)
    tick_y, xlabel_y, note_y = (365, 394, 423) if standalone else (bottom + 26.1575, bottom + 59.441719, bottom + 97.92)
    e = lambda value: escape(json.dumps(value, separators=(",", ":")), quote=True)
    description = data.get("description", "ACT Dense Sampling and UniKey (0p02_time_3), capped at UniKey's first 100% result in the verified robo02 main_figure_v2/ACT_hang_mug/success_rate_sim.csv. The saved query identifies this CSV as v19. Pale shapes show 95% bootstrap distributions with the source plot sample size of 100.")
    if "visualization_note" in data:
        description += " " + data["visualization_note"]
    timing = f' data-curve-timeline="{e(data["curve_timeline"])}"' if "curve_timeline" in data else ""
    lines = [f'<svg class="round-improvement-plot" viewBox="0 0 576 {height:g}" width="1440" height="{height * 2.5:g}" role="img" aria-labelledby="{chart_id}-chart-title {chart_id}-chart-description" style="--round-chart-font-size:{48 * 576 / native_width:g}px" data-stages="{e(data["timeline"])}" data-chart-layout="{e(layout)}"{timing}>',
        f'  <title id="{chart_id}-chart-title">{escape(task)}: success rate by {escape(axis_label.lower())}</title>',
        f'  <desc id="{chart_id}-chart-description">{escape(description)}</desc>',
        *(['  <rect width="576" height="432" fill="#ffffff" />'] if standalone else []),
        f'  <defs><clipPath id="{chart_id}-chart-reveal"><rect data-chart-reveal x="{left}" y="{top}" width="{right-left}" height="{bottom-top}" /></clipPath></defs>',
        '  <g class="round-chart-grid">']
    for tick in range(0, 101, 20):
        lines.append(f'    <line x1="{left}" y1="{y(tick):.6f}" x2="{right}" y2="{y(tick):.6f}" />')
    lines += ['  </g>', '  <g class="round-chart-axes">', f'    <path d="M {left} {top} V {bottom} H {right}" />',
              f'    <path d="M 0 -5.5 L -5.5 5.5 L 5.5 5.5 Z" transform="translate({left} {top})" fill="currentColor" stroke="none" />',
              f'    <path d="M 5.5 0 L -5.5 -5.5 L -5.5 5.5 Z" transform="translate({right} {bottom})" fill="currentColor" stroke="none" />',
              '  </g>', '  <g class="round-chart-tick-marks">']
    span = maximum - minimum
    interval = next(step for step in (1000, 2000, 5000, 10000, 20000, 50000, 100000) if span / step <= 5)
    ticks = sorted({minimum, maximum, *range((minimum // interval + 1) * interval, maximum, interval)})
    # Keep the boundary labels legible when an interior tick is very close.
    ticks = [tick for tick in ticks if tick in (minimum, maximum) or min(tick - minimum, maximum - tick) >= interval * .55]
    for tick in range(0, 101, 20):
        lines.append(f'    <path d="M {left} {y(tick):.6f} h -6" />')
    for tick in ticks:
        lines.append(f'    <path d="M {x(tick):.6f} {bottom} v 6" />')
    lines += ['  </g>', '  <g class="round-chart-ticks">']
    for tick in range(0, 101, 20):
        lines.append(f'    <text x="{left-14}" y="{y(tick)+6.07875:.6f}" text-anchor="end">{tick}%</text>')
    for tick in ticks:
        lines.append(f'    <text x="{x(tick):.6f}" y="{tick_y}" text-anchor="middle">{tick/1000:g}k</text>')
    center = (left + right) / 2
    lines += ['  </g>', f'  <text class="round-chart-axis-title" x="{center}" y="{xlabel_y}" text-anchor="middle">{escape(axis_label)}</text>',
              f'  <text class="round-chart-axis-title" transform="translate(21.570156 {(top+bottom)/2}) rotate(-90)" text-anchor="middle">Success Rate</text>']
    for series in data["series"]:
        points = series["points"]
        values = display_values(data, series)
        lines += [f'  <g data-chart-series="{series["id"]}" data-chart-points="{e(values)}" style="color:{series["color"]}">',
                  '    <g>']
        for point in points:
            if data.get("illustrative_demo") or point.get("illustrative"):
                continue
            n, successes = point["trials"], point["successes"]
            if successes not in (0, n):
                low, high = binom.ppf([.025, .975], n, successes/n).astype(int)
                counts = np.arange(low, high+1)
                density = binom.pmf(counts, n, successes/n)
                widths = np.r_[0, density/density.max()*3.5, 0]
                support = np.r_[low, counts, high]
                coords = [(x(point["steps"])-w, y(k/n*100)) for k,w in zip(support,widths)]
                coords += [(x(point["steps"])+w, y(k/n*100)) for k,w in zip(support[::-1],widths[::-1])]
                shape = "M " + " L ".join(f"{a:.3f} {b:.3f}" for a,b in coords) + " Z"
                lines.append(f'      <path class="round-chart-uncertainty" data-chart-checkpoint="{point["steps"]}" d="{shape}" />')
        coords = " ".join(f'{x(step):.3f},{y(rate):.3f}' for step,rate in values)
        lines.append(f'      <polyline class="round-chart-line" clip-path="url(#{chart_id}-chart-reveal)" points="{coords}" stroke-width="3.2" />')
        for step, rate in [[p["steps"], success_percent(p)] for p in points]:
            lines.append(f'      <circle class="round-chart-point" data-chart-checkpoint="{step}" cx="{x(step):.3f}" cy="{y(rate):.3f}" r="3.25" />')
        complete = next(((step,rate) for step,rate in values if rate == 100), None)
        if complete:
            lines.append(f'      <path class="round-chart-best" data-chart-checkpoint="{complete[0]}" transform="translate({x(complete[0]):.3f} {y(100):.3f})" d="M 0 -11.18034 L -2.510143 -3.454915 L -10.633135 -3.454915 L -4.061496 1.31966 L -6.571639 9.045085 L 0 4.270509 L 6.571639 9.045085 L 4.061496 1.31966 L 10.633135 -3.454915 L 2.510143 -3.454915 Z" />')
        lines.append('    </g>')
        step, rate = values[-1]
        lines.append(f'    <text class="round-chart-label" data-chart-label x="{x(step)-6:.3f}" y="{y(rate)+layout[series["id"]+"LabelOffset"]:.3f}" text-anchor="end">{series["label"]}</text>')
        lines.append('  </g>')
    if not data.get("illustrative_demo"):
        lines.append(f'  <text class="round-chart-note" x="{center}" y="{note_y}" text-anchor="middle">n = 100 · 95% bootstrap</text>')
    lines.append('</svg>')
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", action="store_true")
    parser.add_argument("--host", default="robo02")
    args = parser.parse_args()
    if args.query:
        query(args.host)
    data = json.loads(DATA.read_text())
    published = ROOT / "data/correction-loop.json"
    if published.exists():
        task = next(task for task in json.loads(published.read_text())["tasks"] if task["id"] == "hang-mug")
        data = {**task, "series": task["series"] if task.get("illustrative_demo") else data["series"]}
    path = ROOT / "index.html"
    html = path.read_text()
    replacement = "<!-- hang-mug-improvement-chart:start -->\n" + "\n".join("                  " + line for line in chart(data).splitlines()) + "\n                  <!-- hang-mug-improvement-chart:end -->"
    html, count = re.subn(r"<!-- hang-mug-improvement-chart:start -->[\s\S]*?<!-- hang-mug-improvement-chart:end -->", lambda _: replacement, html)
    if count != 1:
        raise ValueError("Expected one Hang Mug improvement chart")
    for asset in ("assets/round-improvement.js", "assets/site.css",
                  "assets/videos/pipeline/failure-detection-correction/hang-mug/training-rounds.mp4",
                  "assets/videos/pipeline/failure-detection-correction/hang-mug/training-rounds-poster.jpg"):
        html = re.sub(re.escape("./"+asset) + r"(?:\?v=[^\"<>\s]+)?", "./"+asset+"?v="+digest(ROOT/asset)[:12], html)
    path.write_text(html)
    print("Updated the Hang Mug website chart and cache versions.")


if __name__ == "__main__":
    main()

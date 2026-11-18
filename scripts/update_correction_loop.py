#!/usr/bin/env python3
"""Build correction-only videos and synchronized website curves for all four tasks.

All render frames, reviews, source snapshots and exports stay in the sibling
Codegen_Blender_Visualization/data/correction_loop directory. Only finished MP4s,
posters and the final chart manifest are copied to the website.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from html import escape
import json
import math
from pathlib import Path
import re
import shutil
import subprocess

from PIL import Image, ImageDraw, ImageFont

from update_hang_mug_chart import chart, comparison_series, digest


ROOT = Path(__file__).resolve().parents[1]
VISUALIZATION = ROOT.parent / "Codegen_Blender_Visualization"
ARCHIVE = ROOT.parent / "Codegen_Blender_Visualization_artifacts"
OUTPUT = VISUALIZATION / "data/correction_loop"
MEDIA = ROOT / "assets/videos/pipeline/failure-detection-correction"
FPS, HEAD, TAIL = 30, 15, 60
TASKS = {"hang-mug": ("hang_mug", "Hang Mug"),
         "arrange-table": ("table_arrange", "Arrange Table"),
         "flip-and-arrange-shoe": ("flip_then_arrange_shoe", "Flip and Arrange Shoe"),
         "pack-battery": ("pack_battery", "Pack Battery")}
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n")


def series(points, method="unikey"):
    return {"id": method, "label": "UniKey" if method == "unikey" else "Dense Sampling",
            "color": "#37895b" if method == "unikey" else "#6b4935",
            "stroke_width": 3.2, "points": points}


def source_data(task_id, output):
    source_name, label = TASKS[task_id]
    if task_id == "hang-mug":
        data = json.loads((ROOT / "data/hang-mug-improvement.json").read_text())
        for record in data["sources"].values():
            local = Path(record["local_path"])
            if not local.is_absolute():
                local = ROOT / local
            if digest(local) != record["sha256"]:
                raise ValueError(f"Hang Mug source checksum mismatch: {local}")
        measurements = {(s["experiment"], p["steps"]): p for s in data["series"] for p in s["points"]}
        csv_path = Path(data["sources"]["success_rate_sim.csv"]["local_path"])
        with csv_path.open(newline="") as source:
            rows = list(csv.DictReader(source))
        if len(rows) != len(measurements):
            raise ValueError("Hang Mug chart does not retain every CSV checkpoint")
        for row in rows:
            point = measurements[(row["experiment"], int(row["dataset_step"]))]
            if row["policy"] != "ACT" or float(row["success_rate"]) != point["successes"] / point["trials"]:
                raise ValueError(f"Hang Mug source measurement differs: {row}")
        path = ARCHIVE / "hang_mug_rounds_4x3_20261028/training-rounds/metadata.json"
        metadata = json.loads(path.read_text())
        timeline = [{"dataset_step": s["dataset_step"], "start_frame": round(s["start"] * FPS),
                     "end_frame": round(s["end"] * FPS)} for s in data["timeline"]]
        curves = data["series"]
        sources = {"metadata": str(path), "metadata_sha256": digest(path),
                   "evaluation": data["sources"], "source_version": data["source_version"]}
        description = ("ACT simulation evaluations from the verified robo02 main_figure_v2 Hang Mug CSV (v19). "
                       "All 39 Dense Sampling and 18 UniKey measurements are retained. "
                       "The archived correction footage independently uses 10k, 15k, 20k and 28k dataset steps.")
    else:
        path = VISUALIZATION / "data/automatic_detection_correction" / f"{source_name}_iterations_v2/fast_camera_transition_with_success_rate_v3_timeline.json"
        original = json.loads(path.read_text())
        metadata_path = Path(original["render_metadata"])
        metadata = json.loads(metadata_path.read_text())
        manifest_path = Path(original["source_manifest"])
        if digest(manifest_path) != original["source_manifest_sha256"]:
            raise ValueError(f"Archived source manifest changed: {manifest_path}")
        manifest = json.loads(manifest_path.read_text())
        timeline, points, evaluations = [], [], []
        for stage in original["rounds"]:
            record = manifest["files"][stage["evaluation_path"]]
            evaluation = manifest_path.parent / record["local_path"]
            if digest(evaluation) != record["sha256"]:
                raise ValueError(f"Evaluation checksum mismatch: {evaluation}")
            episodes = json.loads(evaluation.read_text())
            successes = sum(episode["evaluation"]["status"] == "success" for episode in episodes)
            if (successes, len(episodes)) != (stage["successes"], stage["episodes"]):
                raise ValueError(f"Evaluation counts differ from the footage: {evaluation}")
            snapshot = output / "sources" / task_id / evaluation.name
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(evaluation, snapshot)
            points.append({"steps": stage["dataset_step"], "successes": successes, "trials": len(episodes),
                           "source": manifest["source_host"] + ":" + stage["evaluation_path"],
                           "sha256": record["sha256"]})
            evaluations.append({"file": str(snapshot), "sha256": record["sha256"]})
            timeline.append({"dataset_step": stage["dataset_step"], "start_frame": stage["start_frame_zero_based"],
                             "end_frame": stage["end_frame_exclusive"]})
        curves = [series(points)]
        # Pack Battery's full cached curves belong to the same source host and
        # experiment as its correction scenes. Shoe's other cached experiment
        # has different results and must not be mixed into this demonstration.
        if task_id == "pack-battery":
            statistics = json.loads((ROOT / "data_stat/statistics.json").read_text())
            task = next(t for t in statistics["tasks"] if t["id"] == source_name)
            curves = [series([{**p, "steps": p["dataset_step"]} for p in s["points"]],
                             "dense" if s["method"] == "dense_sampling" else "unikey")
                      for s in task["series"] if s["domain"] == "simulation" and s["points"]]
            for curve in curves:
                for point in curve["points"]:
                    evaluation = ROOT / "data_stat" / point["source_file"]
                    if digest(evaluation) != point["source_sha256"]:
                        raise ValueError(f"Pack Battery source checksum mismatch: {evaluation}")
                    episodes = json.loads(evaluation.read_text())
                    counts = (sum(e["evaluation"]["status"] == "success" for e in episodes), len(episodes))
                    if counts != (point["successes"], point["trials"]):
                        raise ValueError(f"Pack Battery evaluation count mismatch: {evaluation}")
                    snapshot = output / "sources" / task_id / point["source_sha256"][:20] / "info.json"
                    snapshot.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(evaluation, snapshot)
            measured = {p["steps"]: (p["successes"], p["trials"])
                        for s in curves if s["id"] == "unikey" for p in s["points"]}
            for p in points:
                if measured[p["steps"]] != (p["successes"], p["trials"]):
                    raise ValueError("Pack Battery measurements differ from the rendered experiment")
        sources = {"timeline": str(path), "timeline_sha256": digest(path), "metadata": str(metadata_path),
                   "metadata_sha256": digest(metadata_path), "manifest": str(manifest_path),
                   "manifest_sha256": digest(manifest_path), "evaluations": evaluations}
        path = metadata_path
        description = (f"{label}: verified evaluations from {manifest['source_host']}:{manifest['experiment']}. "
                       "The chart uses only evaluations belonging to these correction scenes.")
        if task_id == "arrange-table":
            description += " The base policy and final checkpoint are indexed by fine-tuning steps; dataset sizes were not recorded."
    if not metadata["complete"]:
        raise ValueError(f"Incomplete source render: {path}")
    axis_label = "Fine-Tuning Steps" if task_id == "arrange-table" else "Dataset Steps"
    for stage in timeline:
        step = stage["dataset_step"]
        stage.update(label=f"{axis_label}: {step / 1000:g}k" if step else f"{axis_label}: 0",
                     start=(HEAD + stage["start_frame"]) / FPS, end=(HEAD + stage["end_frame"]) / FPS)
    timeline[0]["start"] = 0
    count = len(metadata["frames"])
    if timeline[0]["start_frame"] != 0 or timeline[-1]["end_frame"] != count:
        raise ValueError("Correction timeline does not cover the original footage")
    curves = comparison_series(curves)
    minimum = min(p["steps"] for s in curves for p in s["points"])
    maximum = max(p["steps"] for s in curves for p in s["points"])
    curve_timeline = [{"time": 0, "step": minimum}, {"time": HEAD / FPS, "step": minimum}]
    for stage in timeline:
        end = (HEAD + stage["end_frame"] - 1) / FPS
        curve_timeline.append({"time": end, "step": min(maximum, stage["dataset_step"])})
        if stage != timeline[-1]:
            curve_timeline.append({"time": (HEAD + stage["end_frame"]) / FPS,
                                   "step": min(maximum, stage["dataset_step"])})
    data = {"id": task_id, "task": label, "policy": "ACT", "resolution": metadata["resolution"],
            "fps": FPS, "source_motion_frames": count, "opening_hold_frames": HEAD,
            "closing_hold_frames": TAIL, "frame_count": HEAD + count + TAIL,
            "duration": (HEAD + count + TAIL) / FPS, "axis_label": axis_label,
            "timeline": timeline, "curve_timeline": curve_timeline, "series": curves,
            "description": description + " Pale shapes show central 95% bootstrap distributions of binary rollout means (n=100).",
            "sources": sources}
    save_json(output / "sources" / task_id / "render-metadata.json", metadata)
    return data, metadata, path.parent / "rendered"


def annotate(image, frame, caption):
    """Preserve saved keypoints and ghost renders; change only the caption."""
    image = image.convert("RGB")
    draw = ImageDraw.Draw(image)
    hang_mug = "keypoint_pixels" in frame
    pixels = frame["keypoint_pixels"] if hang_mug else frame["pixels"]
    visible = frame["keypoint_visible"] if hang_mug else [True] * len(pixels)
    edges = [(0, 2), (1, 2)] if hang_mug else frame["edges"]
    colors = ["#3B76AF", "#3B76AF", "#529E3F"] if hang_mug else frame["colors"]
    radius, dash, gap, width = (13.5, 13.5, 22.5, 3) if hang_mug else (14, 18, 30, 4)
    if frame.get("phase") != "overview":
        for a, b in edges:
            if not (visible[a] and visible[b]):
                continue
            x, y = pixels[a]
            dx, dy = pixels[b][0] - x, pixels[b][1] - y
            length = math.hypot(dx, dy)
            if length == 0:
                continue
            for offset in range(0, math.ceil(length), round(gap)):
                end = min(length, offset + dash)
                draw.line([(x + dx * offset / length, y + dy * offset / length),
                           (x + dx * end / length, y + dy * end / length)], fill="white", width=width)
        for (x, y), shown, color in zip(pixels, visible, colors):
            if shown:
                draw.polygon([(x, y - radius), (x + radius, y), (x, y + radius), (x - radius, y)],
                             fill=color, outline="white", width=3 if hang_mug else 2)
    draw.text((42, 39), caption, font=ImageFont.truetype(FONT, 48), fill="black", anchor="lt")
    return image


def render(data, metadata, source, output, preview=False):
    folder = output / "work" / data["id"]
    frames = folder / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    representatives = {s["start_frame"] for s in data["timeline"]} | {data["source_motion_frames"] - 1}
    selected = sorted(representatives) if preview else range(data["source_motion_frames"])
    previews = []
    for index in selected:
        stage = next(s for s in data["timeline"] if s["start_frame"] <= index < s["end_frame"])
        name = f"frame_{index + 1:06d}.png"
        with Image.open(source / name) as raw:
            if list(raw.size) != data["resolution"]:
                raise ValueError(f"Unexpected clean frame dimensions: {source / name}")
            image = annotate(raw, metadata["frames"][index], stage["label"])
        image.save(frames / name, compress_level=1)
        if index in representatives:
            previews.append(image.copy())
        if (index + 1) % 60 == 0:
            print(f"{data['task']}: annotated {index + 1}/{data['source_motion_frames']} frames", flush=True)
    width = 480
    height = round(width * data["resolution"][1] / data["resolution"][0])
    review = Image.new("RGB", (width * len(previews), height), "white")
    for index, image in enumerate(previews):
        review.paste(image.resize((width, height)), (index * width, 0))
    review.save(folder / "correction-review.png")
    save_json(folder / "timeline.json", data)
    annotated_metadata = {**metadata, "caption_native_fontsize": 48,
                          "caption_labels": [stage["label"] for stage in data["timeline"]],
                          "frames": [{**frame, "label": next(stage["label"] for stage in data["timeline"]
                                      if stage["start_frame"] <= index < stage["end_frame"])}
                                     for index, frame in enumerate(metadata["frames"])]}
    save_json(folder / "metadata.json", annotated_metadata)
    if preview:
        return
    final = output / "final" / data["id"]
    final.mkdir(parents=True, exist_ok=True)
    video = final / "training-rounds.mp4"
    temporary = folder / "training-rounds.mp4"
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-framerate", str(FPS),
                    "-i", str(frames / "frame_%06d.png"), "-vf",
                    f"tpad=start={HEAD}:stop={TAIL}:start_mode=clone:stop_mode=clone,scale=out_color_matrix=bt709:out_range=tv,setsar=1",
                    "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-threads", "4",
                    "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-colorspace", "bt709", "-movflags", "+faststart", str(temporary)], check=True)
    probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=width,height,nb_frames,r_frame_rate", "-of", "json", str(temporary)], text=True))["streams"][0]
    if ([probe["width"], probe["height"]] != data["resolution"] or int(probe["nb_frames"]) != data["frame_count"] or probe["r_frame_rate"] != "30/1"):
        raise ValueError(f"Encoded correction video does not match its timeline: {probe}")
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(temporary), "-f", "null", "-"], check=True)
    temporary.replace(video)
    with Image.open(frames / "frame_000001.png") as poster:
        poster.save(final / "training-rounds-poster.jpg", quality=94)
    data["outputs"] = {name: {"sha256": digest(final / name)}
                       for name in ("training-rounds.mp4", "training-rounds-poster.jpg")}
    save_json(final / "result.json", data)
    (final / "success-rate.svg").write_text(chart(data) + "\n")
    print(f"{data['task']}: verified {data['frame_count']} frames, {data['duration']:.3f}s", flush=True)


def publish(output, task_ids=None):
    selected = set(task_ids or TASKS)
    tasks = [json.loads((output / "final" / task_id / "result.json").read_text())
             for task_id in TASKS if task_id in selected]
    figures = []
    for task in tasks:
        index = list(TASKS).index(task['id'])
        (output / "final" / task["id"] / "success-rate.svg").write_text(chart(task) + "\n")
        destination = MEDIA / task["id"]
        destination.mkdir(parents=True, exist_ok=True)
        for name, record in task["outputs"].items():
            source = output / "final" / task["id"] / name
            if digest(source) != record["sha256"]:
                raise ValueError(f"Final asset checksum mismatch: {source}")
            shutil.copy2(source, destination / name)
        save_json(destination / "training-rounds-render-info.json", {
            "output": str((destination / "training-rounds.mp4").relative_to(ROOT)),
            "output_sha256": task["outputs"]["training-rounds.mp4"]["sha256"],
            "resolution": task["resolution"], "fps": task["fps"], "frame_count": task["frame_count"],
            "duration": task["duration"], "complete": True, "encoded_video_verified": True,
            "caption_native_fontsize": task.get("caption_native_fontsize", 48),
            "caption_background": task.get("caption_background"), "caption_labels": [stage["label"] for stage in task["timeline"]],
            "correction_start_seconds": [stage["correction_start_seconds"] for stage in task["timeline"]
                                         if "correction_start_seconds" in stage],
            "average_correction_start_seconds": [stage["average_correction_start_seconds"] for stage in task["timeline"]
                                                 if "average_correction_start_seconds" in stage],
            "average_caption_labels": [stage["average_label"] for stage in task["timeline"] if "average_label" in stage],
            "illustrative_demo": task.get("illustrative_demo", False),
            "comparison_policy": task.get("comparison_policy"),
            "artifact_directory": str(output / "work" / task["id"]),
            "source_metadata": task["sources"]["metadata"],
            "source_metadata_sha256": task["sources"]["metadata_sha256"],
            "results_manifest": "data/correction-loop.json"})
        urls = {name: "./" + str((destination / name).relative_to(ROOT)) + "?v=" + record["sha256"][:12]
                for name, record in task["outputs"].items()}
        hidden = " hidden" if index else ""
        title = escape(task["task"])
        width, height = task["resolution"]
        label = escape(task["task"] + ": automatic corrections and success rate by " + task["axis_label"].lower())
        video = urls["training-rounds.mp4"]
        poster = urls["training-rounds-poster.jpg"]
        figures.append(f'''            <figure class="automatic-corrections-video" id="iterations-{task['id']}" data-correction-loop aria-label="{label}"{hidden}>
              <div class="round-improvement-grid">
                <div class="round-improvement-video">
                  <video controls muted playsinline preload="none" data-duration="{task['duration']:.6f}" poster="{poster}" width="{width}" height="{height}" aria-label="{label}">
                    <source src="{video}" type="video/mp4" />
                    Your browser does not support embedded video. <a href="{video}">Open the {title} automatic correction video.</a>
                  </video>
                </div>
                <div class="round-improvement-chart">
                  <!-- {task['id']}-improvement-chart:start -->
{chr(10).join('                  ' + line for line in chart(task).splitlines())}
                  <!-- {task['id']}-improvement-chart:end -->
                </div>
              </div>
            </figure>''')
    path = ROOT / "index.html"
    html = path.read_text()
    if selected == set(TASKS):
        start = html.index('          <div class="iterations-videos"')
        end = html.index("\n      </section>", start)
        html = html[:start] + '          <div class="iterations-videos" role="region" aria-label="Selected automatic correction demonstration and results">\n' + "\n".join(figures) + "\n          </div>" + html[end:]
    else:
        for task, figure in zip(tasks, figures):
            pattern = r'<figure class="automatic-corrections-video" id="iterations-' + re.escape(task['id']) + r'"[\s\S]*?</figure>'
            html, count = re.subn(pattern, lambda _: figure.lstrip(), html)
            if count != 1:
                raise ValueError(f"Expected one existing correction panel for {task['id']}")
    for asset in ("assets/round-improvement.js", "assets/video-controls.js", "assets/video-autoplay.js", "assets/site.css"):
        html = re.sub(re.escape("./" + asset) + r"(?:\?v=[^\"<>\s]+)?", "./" + asset + "?v=" + digest(ROOT / asset)[:12], html)
    path.write_text(html)
    result = {"schema_version": 1, "generated_at": datetime.now(timezone.utc).isoformat(),
              "artifact_directory": str(output), "tasks": tasks}
    if selected != set(TASKS):
        current = json.loads((ROOT / "data/correction-loop.json").read_text())
        replacements = {task['id']: task for task in tasks}
        result = {**current, "generated_at": result['generated_at'],
                  "task_artifact_directories": {**current.get('task_artifact_directories', {}),
                                                **{task_id: str(output) for task_id in selected}},
                  "tasks": [replacements.get(task['id'], task) for task in current['tasks']]}
    save_json(output / "correction-loop.json", result)
    save_json(ROOT / "data/correction-loop.json", result)
    print(f"Published {len(tasks)} correction videos, posters and synchronized SVG charts to the website.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    parser.add_argument("--task", choices=list(TASKS), action="append")
    parser.add_argument("--preview", action="store_true", help="Render representative correction frames without publishing")
    parser.add_argument("--publish-only", action="store_true", help="Publish the verified final exports without re-encoding")
    args = parser.parse_args()
    output = args.output_dir.resolve()
    if output.is_relative_to(ROOT):
        parser.error("Intermediate outputs must stay outside the website checkout")
    if not args.publish_only:
        for task_id in args.task or TASKS:
            data, metadata, source = source_data(task_id, output)
            render(data, metadata, source, output, preview=args.preview)
    if not args.preview:
        publish(output, args.task)


if __name__ == "__main__":
    main()

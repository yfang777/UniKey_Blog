#!/usr/bin/env python3
"""Compose the four validated keypoint presentations into one 60-second video."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
import shutil
import subprocess

from export_keypoint_videos import ROOT, SOURCES, digest, probe


LABELS = ("Hang Mug", "Arrange Table", "Flip and Arrange Shoe", "Pack Battery")
TILE_WIDTH, TILE_HEIGHT, LABEL_HEIGHT, GAP = 1280, 720, 64, 32
FPS, FRAMES = 30, 1800
WIDTH = 2 * TILE_WIDTH + GAP
HEIGHT = 2 * (TILE_HEIGHT + LABEL_HEIGHT) + GAP


def compose(source_dir):
    inputs, filters, panels = [], [], []
    font = "assets/fonts/source-serif-4-latin.woff2"
    for i, ((task, filename), label) in enumerate(zip(SOURCES.items(), LABELS)):
        source = source_dir / filename
        validation_path = source.with_name(source.stem + "_validation.json")
        validation = json.loads(validation_path.read_text())
        if digest(source) != validation["video_sha256"]:
            raise ValueError(f"{task}: presentation changed since validation")
        if not validation["full_frame"] or not validation["source_captions_preserved"] or validation["review_badges"]:
            raise ValueError(f"{task}: expected the full presentation with original counters")
        native, _ = probe(source)
        count = int(native["nb_frames"])
        if (Fraction(native["avg_frame_rate"]) != FPS or count != validation["decoded_frames"]
                or not FRAMES - 12 <= count <= FRAMES
                or native["width"] * 9 != native["height"] * 16):
            raise ValueError(f"{task}: unexpected source timeline or aspect ratio")
        hold = FRAMES - count
        inputs += ["-threads", "2", "-i", str(source)]
        filters.append(
            f"[{i}:v]setpts=PTS-STARTPTS,scale={TILE_WIDTH}:{TILE_HEIGHT}:flags=lanczos,setsar=1,"
            f"tpad=stop_mode=clone:stop={hold},trim=end_frame={FRAMES},setpts=N/({FPS}*TB),"
            f"pad={TILE_WIDTH}:{TILE_HEIGHT+LABEL_HEIGHT}:0:{LABEL_HEIGHT}:color=0xf6f6ef,"
            f"drawtext=fontfile={font}:text='{label}':fontsize=40:fontcolor=0x0c0c0c:"
            f"x=0:y=({LABEL_HEIGHT}-text_h)/2[p{i}]"
        )
        panels.append({
            "task": task, "label": label, "source": filename,
            "source_sha256": validation["video_sha256"],
            "annotations_sha256": validation["annotations_sha256"],
            "source_frames": count, "final_frame_hold_frames": hold,
            "final_frame_hold_seconds": hold / FPS,
            "footage_xywh": [(i % 2) * (TILE_WIDTH + GAP),
                (i // 2) * (TILE_HEIGHT + LABEL_HEIGHT + GAP) + LABEL_HEIGHT, TILE_WIDTH, TILE_HEIGHT],
        })
    filters.append(
        f"[p0][p1][p2][p3]xstack=inputs=4:layout=0_0|{TILE_WIDTH+GAP}_0|"
        f"0_{TILE_HEIGHT+LABEL_HEIGHT+GAP}|{TILE_WIDTH+GAP}_{TILE_HEIGHT+LABEL_HEIGHT+GAP}:"
        "fill=0xf6f6ef:shortest=1,format=yuv420p[out]"
    )
    target = source_dir / "four_tasks_keypoints.mp4"
    pending = target.with_suffix(".pending.mp4")
    poster = target.with_suffix(".jpg")
    command = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex_threads", "4",
        "-filter_complex", ";".join(filters), "-map", "[out]", "-an", "-frames:v", str(FRAMES),
        "-r", str(FPS), "-c:v", "libx264", "-preset", "fast", "-crf", "22",
        "-pix_fmt", "yuv420p", "-threads", "6", "-movflags", "+faststart", str(pending)]
    print(f"Encoding {WIDTH} × {HEIGHT}, {FRAMES} frames, four synchronized panels…", flush=True)
    subprocess.run(command, cwd=ROOT, check=True)
    video, info = probe(pending, decode=True)
    if (int(video["nb_read_frames"]) != FRAMES or Fraction(video["avg_frame_rate"]) != FPS
            or [video["width"], video["height"]] != [WIDTH, HEIGHT]
            or float(video["duration"]) != FRAMES / FPS
            or video["codec_name"] != "h264" or video["pix_fmt"] != "yuv420p"
            or any(s["codec_type"] == "audio" for s in info["streams"])):
        raise ValueError("Composite validation failed")
    pending.replace(target)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(target),
        "-frames:v", "1", "-update", "1", "-q:v", "2", str(poster)], check=True)
    manifest = {
        "video": "combined.mp4", "video_sha256": digest(target),
        "poster": "combined.jpg", "poster_sha256": digest(poster), "poster_frame": 0,
        "width": WIDTH, "height": HEIGHT, "frames": FRAMES, "fps": FPS,
        "duration_seconds": FRAMES / FPS, "bytes": target.stat().st_size,
        "layout": "2x2", "panels": panels, "label_height": LABEL_HEIGHT, "gap": GAP,
        "font_sha256": digest(ROOT / font), "full_source_frames": True,
        "source_captions_preserved": True, "review_badges": False, "audio": "none",
        "decoded_frames": int(video["nb_read_frames"]),
    }
    (source_dir / "four_tasks_keypoints_validation.json").write_text(json.dumps(manifest, indent=2) + "\n")
    destination = ROOT / "assets/videos/realworld-keypoints"
    destination.mkdir(parents=True, exist_ok=True)
    for source, filename in [(target, manifest["video"]), (poster, manifest["poster"])]:
        staging = destination / ("pending-" + filename)
        shutil.copy2(source, staging)
        staging.replace(destination / filename)
    (destination / "combined-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    page = ROOT / "index.html"
    html = page.read_text()
    for kind in ("video", "poster"):
        url = "./assets/videos/realworld-keypoints/" + manifest[kind]
        html = re.sub(re.escape(url) + r'(?:\?v=[^"\s<>]*)?',
                      url + "?v=" + manifest[kind + "_sha256"][:12], html)
    page.write_text(html)
    print(f"Ready: {target} ({manifest['bytes']/1024/1024:.1f} MiB)", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=ROOT.parent / "Codegen_Blender_Visualization/data/real_video_keypoints")
    args = parser.parse_args()
    compose(args.source_dir.resolve())

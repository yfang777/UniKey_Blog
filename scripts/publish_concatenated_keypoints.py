#!/usr/bin/env python3
"""Publish both four-task rollout editions with matched counters."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
import subprocess
import tempfile

from export_keypoint_videos import ROOT, digest, probe
from rollout_counters import CLOCK_H, CLOCK_W, H, W, X, prepare


def encode(source, patch, clock, plain, timed):
    inputs = ["ffmpeg", "-y", "-v", "error", "-threads", "5", "-i", str(source)]
    for file, fmt, width, height in [(patch, "bgr24", W, H), (clock, "bgra", CLOCK_W, CLOCK_H)]:
        inputs += ["-f", "rawvideo", "-pixel_format", fmt, "-video_size", f"{width}x{height}",
                   "-framerate", "30", "-i", str(file)]
    # Composite at the native resolution before both editions receive the same downsample.
    graph = (f"[0:v][1:v]overlay={X}:0:shortest=1,split[base][clockbase];"
             "[clockbase][2:v]overlay=24:8:shortest=1[clocked];"
             "[base]scale=2560:1440:flags=lanczos,setsar=1[plain];"
             "[clocked]scale=2560:1440:flags=lanczos,setsar=1[timed]")
    cmd = inputs + ["-filter_complex_threads", "4", "-filter_complex", graph]
    for stream, target in [("plain", plain), ("timed", timed)]:
        cmd += ["-map", f"[{stream}]", "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "22",
                "-pix_fmt", "yuv420p", "-threads", "6", "-movflags", "+faststart", str(target)]
    subprocess.run(cmd, check=True)


def publish(source):
    validation_path = source.with_name(source.stem + "_validation.json")
    validation = json.loads(validation_path.read_text())
    if digest(source) != validation["video_sha256"]:
        raise ValueError("Source MP4 changed since validation")
    if (validation["added_text"] or validation["gap"] or not validation["source_captions_preserved"]
            or [validation["width"], validation["height"], validation["fps"], validation["frames"]]
            != [3840, 2160, 30, 1800]):
        raise ValueError("Expected the native gapless four-task rollout with its recorded captions")

    dest = ROOT / "assets/videos/realworld-keypoints"
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest) as scratch:
        folder = Path(scratch)
        patch, clock, starts = prepare(source, folder, validation["frames"])
        base = folder / "concatenated.mp4"
        timed = folder / "concatenated-elapsed.mp4"
        encode(source, patch, clock, base, timed)
        finish(source, validation_path, base, timed, starts, dest)


def finish(source, validation_path, base, timed, starts, dest):
    for path in (base, timed):
        video, info = probe(path, decode=True)
        if (int(video["nb_read_frames"]) != 1800 or Fraction(video["avg_frame_rate"]) != 30
                or float(video["duration"]) != 60 or [video["width"], video["height"]] != [2560, 1440]
                or video["codec_name"] != "h264" or video["pix_fmt"] != "yuv420p"
                or len(info["streams"]) != 1):
            raise ValueError(f"Unexpected web encode: {path}")
    poster = base.with_suffix(".jpg")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(base), "-frames:v", "1",
                    "-update", "1", "-q:v", "2", str(poster)], check=True)
    manifest = {
        "source": source.name, "source_sha256": digest(source),
        "source_validation_sha256": digest(validation_path),
        "video": base.name, "video_sha256": digest(base), "bytes": base.stat().st_size,
        "poster": poster.name, "poster_sha256": digest(poster), "poster_frame": 0,
        "elapsed_video": timed.name, "elapsed_video_sha256": digest(timed),
        "elapsed_clock": {"base_speed": 30, "first_frame": "00:00", "last_frame": "29:59"},
        "width": 2560, "height": 1440, "decoded_frames": 1800, "fps": "30/1", "duration_seconds": 60,
        "layout": "2x2", "full_frame": True, "gap": 0, "audio": "none",
        "mug_count_start_frames": starts, "caption_reference": "Pack Battery in the source grid",
    }
    page = ROOT / "index.html"
    html = page.read_text()
    for key, path in [("video", base), ("poster", poster), ("elapsed_video", timed)]:
        url = "./assets/videos/realworld-keypoints/" + path.name
        html = re.sub(re.escape(url) + r'(?:\?v=[^"\s<>]*)?', url + "?v=" + manifest[key + "_sha256"][:12], html)
        path.replace(dest / path.name)
    (dest / "concatenated-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    page.write_text(html)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT.parent / "Codegen_Blender_Visualization/data/real_video_keypoints/four_tasks_keypoints_concatenated.mp4")
    publish(parser.parse_args().source.resolve())

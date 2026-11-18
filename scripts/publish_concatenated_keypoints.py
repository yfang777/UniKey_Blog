#!/usr/bin/env python3
"""Prepare the approved, gapless four-task MP4 for the website's opening player."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
import subprocess

from export_keypoint_videos import ROOT, digest, probe


def publish(source):
    validation_path = source.with_name(source.stem + "_validation.json")
    validation = json.loads(validation_path.read_text())
    if digest(source) != validation["video_sha256"]:
        raise ValueError("Source MP4 changed since validation")
    if validation["added_text"] or validation["gap"] or not validation["source_captions_preserved"]:
        raise ValueError("Expected the approved composition without added titles or gaps")
    native, _ = probe(source)
    destination = ROOT / "assets/videos/realworld-keypoints"
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / "concatenated.mp4"
    pending = target.with_suffix(".pending.mp4")
    poster = target.with_suffix(".jpg")
    print("Preparing the 2560 × 1440 web copy of the concatenated MP4…", flush=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-threads", "4", "-i", str(source),
        "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=2560:1440:flags=lanczos,setsar=1",
        "-c:v", "libx264", "-preset", "fast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-threads", "6", "-c:a", "copy", "-movflags", "+faststart", str(pending)], check=True)
    video, _ = probe(pending, decode=True)
    if (int(video["nb_read_frames"]) != validation["frames"]
            or Fraction(video["avg_frame_rate"]) != Fraction(native["avg_frame_rate"])
            or float(video["duration"]) != validation["duration_seconds"]
            or [video["width"], video["height"]] != [2560, 1440]
            or video["codec_name"] != "h264" or video["pix_fmt"] != "yuv420p"):
        raise ValueError("Web copy failed validation")
    pending.replace(target)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(target),
        "-frames:v", "1", "-update", "1", "-q:v", "2", str(poster)], check=True)
    manifest = {
        "source": source.name, "source_sha256": validation["video_sha256"],
        "source_validation_sha256": digest(validation_path),
        "video": target.name, "video_sha256": digest(target),
        "poster": poster.name, "poster_sha256": digest(poster), "poster_frame": 0,
        "width": video["width"], "height": video["height"],
        "decoded_frames": int(video["nb_read_frames"]), "fps": video["avg_frame_rate"],
        "duration_seconds": float(video["duration"]), "bytes": target.stat().st_size,
        "layout": "2x2", "full_frame": True, "source_captions_preserved": True,
        "added_text": False, "gap": 0, "audio": validation["audio"],
    }
    (destination / "concatenated-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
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
    parser.add_argument("--source", type=Path, default=ROOT.parent / "Codegen_Blender_Visualization/data/real_video_keypoints/four_tasks_keypoints_concatenated.mp4")
    args = parser.parse_args()
    publish(args.source.resolve())

#!/usr/bin/env python3
"""Create web copies of the four validated real-video keypoint presentations."""

import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parent.parent
SOURCES = {
    "hang-mug": "hang_mug_w_text_v2_keypoints.mp4",
    "arrange-table": "table_arrange_v4_keypoints.mp4",
    "flip-and-arrange-shoe": "flip_then_arrange_shoe_v4_keypoints.mp4",
    "pack-battery": "pack_battery_v4_keypoints.mp4",
}


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def probe(path, decode=False):
    command = ["ffprobe", "-v", "error"]
    if decode:
        command.append("-count_frames")
    command += ["-show_streams", "-show_format", "-of", "json", str(path)]
    info = json.loads(subprocess.check_output(command))
    return next(s for s in info["streams"] if s["codec_type"] == "video"), info


def export(task, source_dir, destination):
    source = source_dir / SOURCES[task]
    validation_path = source.with_name(source.stem + "_validation.json")
    validation = json.loads(validation_path.read_text())
    source_hash = digest(source)
    if validation["video_sha256"] != source_hash:
        raise ValueError(f"{task}: presentation changed since validation")
    if (not validation["source_captions_preserved"] or validation["review_badges"]
            or not validation["full_frame"]):
        raise ValueError(f"{task}: expected a full-frame presentation with source captions")
    native, _ = probe(source)
    target = destination / f"{task}.mp4"
    pending = destination / f"{task}.pending.mp4"
    poster = destination / f"{task}.jpg"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(source),
        "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=1920:1080:flags=lanczos,setsar=1",
        "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p",
        "-threads", "4", "-c:a", "copy", "-movflags", "+faststart", str(pending)], check=True)
    video, _ = probe(pending, decode=True)
    if (int(video["nb_read_frames"]) != validation["decoded_frames"]
            or Fraction(video["avg_frame_rate"]) != Fraction(native["avg_frame_rate"])
            or [video["width"], video["height"]] != [1920, 1080]
            or video["codec_name"] != "h264" or video["pix_fmt"] != "yuv420p"):
        raise ValueError(f"{task}: web encode changed the timeline or format")
    # Copy the audio bitstream unchanged and verify it independently of MP4 metadata.
    audio_hashes = []
    for path in (source, pending):
        audio_hashes.append(subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path),
            "-map", "0:a:0", "-c:a", "copy", "-f", "hash", "-hash", "sha256", "-"], text=True).strip())
    if audio_hashes[0] != audio_hashes[1]:
        raise ValueError(f"{task}: audio payload changed")
    pending.replace(target)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(target),
        "-frames:v", "1", "-update", "1", "-q:v", "2", str(poster)], check=True)
    entry = {
        "source": source.name, "source_sha256": source_hash,
        "source_validation_sha256": digest(validation_path),
        "annotations_sha256": validation["annotations_sha256"],
        "video": target.name, "video_sha256": digest(target),
        "poster": poster.name, "poster_sha256": digest(poster), "poster_frame": 0,
        "width": video["width"], "height": video["height"],
        "frames": int(video["nb_read_frames"]), "fps": video["avg_frame_rate"],
        "duration_seconds": float(video["duration"]), "bytes": target.stat().st_size,
        "full_frame": True, "source_captions_preserved": True, "review_badges": False,
        "source_audio_payload_identical": True,
    }
    print(f"{task}: {entry['frames']} frames, {entry['bytes']/1024/1024:.1f} MiB", flush=True)
    return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=ROOT.parent / "Codegen_Blender_Visualization/data/real_video_keypoints")
    parser.add_argument("--task", choices=SOURCES)
    args = parser.parse_args()
    destination = ROOT / "assets/videos/realworld-keypoints"
    destination.mkdir(parents=True, exist_ok=True)
    manifest_path = destination / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    for task in ([args.task] if args.task else SOURCES):
        manifest[task] = export(task, args.source_dir, destination)
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    page = ROOT / "index.html"
    html = page.read_text()
    for entry in manifest.values():
        for kind in ("video", "poster"):
            url = "./assets/videos/realworld-keypoints/" + entry[kind]
            html = re.sub(re.escape(url) + r'(?:\?v=[^"\s<>]*)?',
                          url + "?v=" + entry[kind + "_sha256"][:12], html)
    page.write_text(html)


if __name__ == "__main__":
    main()

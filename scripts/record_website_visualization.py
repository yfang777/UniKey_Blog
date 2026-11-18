#!/usr/bin/env python3
"""Record the actual Hang Mug website visualization at 1920 × 1080 / 30 fps.

Requires Python Playwright, Pillow, Chrome/Chromium, FFmpeg, and FFprobe:
  python -m pip install playwright pillow
  python scripts/record_website_visualization.py --preview
  python scripts/record_website_visualization.py

The local range-capable preview server starts and stops automatically. Only the
recording browser's DOM is reframed; website sources and media are never edited.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from fractions import Fraction
from functools import partial
import hashlib
from http.server import ThreadingHTTPServer
import io
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from urllib.parse import unquote, urlsplit

from preview import MediaHandler


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "assets/videos/pipeline/failure-detection-correction/hang-mug/training-rounds.mp4"
DATA = ROOT / "data/hang-mug-improvement.json"
OUTPUT = ROOT.parent / "Codegen_Blender_Visualization/data/correction_loop/recordings/hang-mug-website.mp4"
WIDTH, HEIGHT, FPS = 1920, 1080, 30
PREVIEW_FRAMES = (0, 99, 100, 128, 184, 212, 248, 276, 319)

# Reuse the site's nodes, styles, controls, and chart handler. Autoplay and page
# navigation are disabled only in this isolated browser so seeks own the clock.
PREPARE = """() => {
  const picker = document.querySelector('.iterations-picker');
  const panels = document.querySelector('.iterations-videos');
  if (!picker || !panels) throw new Error('Policy improvement section not found');
  const shell = document.createElement('main');
  shell.className = 'article-shell recording-shell';
  shell.append(picker, panels);
  document.body.replaceChildren(shell);
  document.documentElement.style.scrollBehavior = 'auto';
  window.scrollTo(0, 0);
  const video = document.querySelector('#iterations-hang-mug video');
  video.pause();
  video.preload = 'auto';
  video.load();
}"""

SEEK = """async ({time, frame, playing, fps}) => {
  const video = document.querySelector('#iterations-hang-mug video');
  const chart = document.querySelector('#iterations-hang-mug .round-improvement-plot');
  video.pause();
  let metadata = window.recordingMetadata;
  const changedFrame = !metadata || Math.abs(metadata.mediaTime - frame / fps) > .001;
  let callbackId;
  let timeout;
  const presented = changedFrame ? new Promise((resolve, reject) => {
    timeout = setTimeout(() => reject(new Error(`Video frame ${frame} was not presented`)), 15000);
    const receive = (now, value) => {
      if (Math.abs(value.mediaTime - frame / fps) < .001) {
        clearTimeout(timeout);
        window.recordingMetadata = value;
        resolve(value);
      } else callbackId = video.requestVideoFrameCallback(receive);
    };
    callbackId = video.requestVideoFrameCallback(receive);
  }) : Promise.resolve(metadata);
  try {
    if (Math.abs(video.currentTime - time) > .000001) {
      await new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          video.removeEventListener('seeked', seeked);
          reject(new Error(`Seek to ${time} timed out`));
        }, 15000);
        const seeked = () => { clearTimeout(timer); resolve(); };
        video.addEventListener('seeked', seeked, {once: true});
        video.currentTime = time;
      });
    }
    metadata = await presented;
    video.dispatchEvent(new Event('timeupdate'));
    // The source remains paused during deterministic capture. Reflect the
    // intended playback state in the existing control, without advancing time.
    const toggle = video.closest('.video-player').querySelector('.video-controls button');
    toggle.querySelector('path').setAttribute('d', playing ? 'M9 5v14M15 5v14' : 'M8 5l11 7-11 7Z');
    toggle.setAttribute('aria-label', `${playing ? 'Pause' : 'Play'} ${video.getAttribute('aria-label')}`);
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    return {
      source_frame: frame,
      requested_time: time,
      current_time: video.currentTime,
      presented_time: metadata.mediaTime,
      chart_round: Number(chart.dataset.round),
      progress: Number(video.closest('.video-player').querySelector('input').value),
      playing
    };
  } finally {
    clearTimeout(timeout);
    if (callbackId !== undefined) video.cancelVideoFrameCallback(callbackId);
  }
}"""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def probe(path: Path) -> dict:
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=codec_name,pix_fmt,width,height,r_frame_rate,nb_frames,color_space,color_range:format=duration",
        "-of", "json", str(path),
    ], text=True))


@contextmanager
def preview_server():
    handler = partial(MediaHandler, directory=str(ROOT))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            worker.join()


def expected_round(time: float, stages: list[dict]) -> float:
    index = max(i for i, stage in enumerate(stages) if time >= stage["start"])
    if index == 0:
        return stages[0]["round"]
    previous = stages[index - 1]["round"]
    progress = min(1, max(0, (time - stages[index]["start"]) / .9))
    return previous + (stages[index]["round"] - previous) * progress


def validate_sample(sample: dict, stages: list[dict]):
    frame = sample["source_frame"]
    if abs(sample["presented_time"] - frame / FPS) > .001:
        raise ValueError(f"Wrong decoded video frame: {sample}")
    if abs(sample["current_time"] - sample["requested_time"]) > .001:
        raise ValueError(f"Media clock drift: {sample}")
    if abs(sample["chart_round"] - expected_round(sample["current_time"], stages)) > .001:
        raise ValueError(f"Chart is out of sync: {sample}")


def restrict_requests(route):
    path = unquote(urlsplit(route.request.url).path)
    if path in {"/assets/site.js", "/assets/video-autoplay.js", "/assets/presentation.js"}:
        route.fulfill(status=200, content_type="application/javascript", body="")
    elif (path in {"/", "/index.html", "/assets/site.css", "/assets/video-controls.js",
                   "/assets/pipeline.js", "/assets/round-improvement.js"}
          or path.startswith("/assets/fonts/")
          or path.startswith("/assets/videos/pipeline/failure-detection-correction/hang-mug/training-rounds")):
        route.continue_()
    else:
        route.abort()


def prepare_page(page, url: str) -> dict:
    page.route("**/*", restrict_requests)
    page.goto(url, wait_until="load")
    page.wait_for_function("document.querySelector('.iterations-picker').hidden === false")
    page.evaluate(PREPARE)
    # 965 CSS pixels is the site's full article width. Scale that exact layout
    # into the export, preserving the 4:3 footage and the square SVG canvas.
    scale = (WIDTH - 36) / 965
    page.add_style_tag(content=f"""
      html, body {{ width: 100%; height: 100%; overflow: hidden; }}
      .recording-shell {{ position: absolute; left: 18px; top: 28px;
        width: 965px; margin: 0; transform: scale({scale}); transform-origin: top left; }}
      .recording-shell .iterations-picker {{ margin-top: 0; }}
      *, *::before, *::after {{ transition: none !important; animation: none !important; }}
    """)
    page.evaluate("document.fonts.ready")
    page.wait_for_function("""() => {
      const video = document.querySelector('#iterations-hang-mug video');
      if (video.error) throw new Error(video.error.message);
      return video.readyState >= 2 && Number.isFinite(video.duration);
    }""")
    geometry = page.evaluate("""() => {
      const rect = selector => {
        const {x, y, width, height} = document.querySelector(selector).getBoundingClientRect();
        return {x, y, width, height};
      };
      return {
        picker: rect('.iterations-picker'), video: rect('#iterations-hang-mug video'),
        controls: rect('#iterations-hang-mug .video-controls'),
        chart: rect('#iterations-hang-mug .round-improvement-plot'),
        note: rect('#iterations-hang-mug .round-chart-note'),
        buttons: document.querySelectorAll('.iterations-picker button').length,
        duration: document.querySelector('#iterations-hang-mug video').duration
      };
    }""")
    for name in ("picker", "video", "controls", "chart", "note"):
        box = geometry[name]
        if (box["x"] < 0 or box["y"] < 0 or box["x"] + box["width"] > WIDTH + .1
                or box["y"] + box["height"] > HEIGHT + .1):
            raise ValueError(f"Clipped {name}: {box}")
    if geometry["buttons"] != 4 or abs(geometry["video"]["width"] / geometry["video"]["height"] - 4 / 3) > .001:
        raise ValueError(f"Unexpected visualization layout: {geometry}")
    return geometry


def make_review(images: list[tuple[str, bytes]], destination: Path):
    from PIL import Image, ImageDraw, ImageFont

    sheet = Image.new("RGB", (WIDTH, HEIGHT), "#f6f6ef")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.truetype("DejaVuSans.ttf", 16)
    for index, (label, png) in enumerate(images):
        image = Image.open(io.BytesIO(png)).convert("RGB")
        image.thumbnail((640, 335), getattr(Image, "Resampling", Image).LANCZOS)
        x, y = index % 3 * 640, index // 3 * 360
        sheet.paste(image, (x + (640 - image.width) // 2, y + 22))
        draw.text((x + 10, y + 3), label, fill="#303630", font=font)
    sheet.save(destination)


def render(args):
    from playwright.sync_api import sync_playwright

    destination = args.output.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    poster = destination.with_name(destination.stem + "-poster.png")
    review = destination.with_name(destination.stem + "-review.png")
    report = destination.with_name(destination.stem + "-render-info.json")
    stages = json.loads(DATA.read_text())["timeline"]
    source_info = probe(SOURCE)
    source_stream = source_info["streams"][0]
    source_frames = int(source_stream["nb_frames"])
    if (Fraction(source_stream["r_frame_rate"]) != FPS or source_frames != 320
            or (source_stream["width"], source_stream["height"]) != (1440, 1080)):
        raise ValueError(f"Unexpected source footage: {source_info}")
    dependencies = [Path(__file__).resolve(), ROOT / "index.html", ROOT / "assets/site.css", ROOT / "assets/video-controls.js",
                    ROOT / "assets/pipeline.js", ROOT / "assets/round-improvement.js",
                    ROOT / "assets/fonts/source-serif-4-latin.woff2", DATA, SOURCE]
    source_hashes = {str(path.relative_to(ROOT)): sha256(path) for path in dependencies}
    opening_frames = round(args.opening_hold * FPS)
    closing_frames = round(args.closing_hold * FPS)
    samples, images, errors = [], [], []

    # Temporary output is published only after encoding, decoding, and all
    # per-frame synchronization checks succeed. A failed run retains prior exports.
    with tempfile.TemporaryDirectory(prefix=".unikey-recording-", dir=destination.parent) as temporary:
        temporary_video = Path(temporary) / destination.name
        with preview_server() as url, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=args.browser, headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage", "--force-color-profile=srgb"])
            try:
                page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT},
                                        device_scale_factor=1, reduced_motion="no-preference")
                page.set_default_timeout(30000)
                page.on("pageerror", lambda error: errors.append(str(error)))
                geometry = prepare_page(page, url)
                print(f"Prepared {WIDTH}×{HEIGHT} website capture; source: {source_frames} frames at {FPS} fps", flush=True)

                def capture(frame: int, playing: bool = True, final: bool = False):
                    time = geometry["duration"] - .0001 if final else frame / FPS + .0001
                    sample = page.evaluate(SEEK, {"time": time, "frame": frame, "playing": playing, "fps": FPS})
                    validate_sample(sample, stages)
                    samples.append(sample)
                    png = page.screenshot(type="png", animations="allow")
                    return png

                if args.preview:
                    for frame in PREVIEW_FRAMES:
                        png = capture(frame, playing=frame != source_frames - 1, final=frame == source_frames - 1)
                        images.append((f"Frame {frame:03d} · {samples[-1]['current_time']:.3f}s · round {samples[-1]['chart_round']:g}", png))
                        preview_directory = destination.with_name(destination.stem + "-preview")
                        preview_directory.mkdir(exist_ok=True)
                        (preview_directory / f"frame-{frame:03d}.png").write_bytes(png)
                        print(f"Preview frame {frame}: chart round {samples[-1]['chart_round']:g}", flush=True)
                    final_png = images[-1][1]
                else:
                    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                               "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "png", "-i", "pipe:0",
                               "-an", "-c:v", "libx264", "-preset", "slow", "-crf", "17", "-threads", "4",
                               "-pix_fmt", "yuv420p", "-vf", "scale=out_color_matrix=bt709:out_range=tv,setsar=1",
                               "-movflags", "+faststart",
                               "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                               str(temporary_video)]
                    with (Path(temporary) / "encoder.log").open("w+") as log:
                        encoder = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=log)
                        try:
                            opening = capture(0, playing=False)
                            for _ in range(opening_frames):
                                encoder.stdin.write(opening)
                            for frame in range(source_frames):
                                png = capture(frame)
                                encoder.stdin.write(png)
                                if frame in PREVIEW_FRAMES:
                                    images.append((f"Frame {frame:03d} · {samples[-1]['current_time']:.3f}s · round {samples[-1]['chart_round']:g}", png))
                                if (frame + 1) % 30 == 0 or frame == source_frames - 1:
                                    print(f"Captured {frame + 1}/{source_frames} source frames", flush=True)
                            final_png = capture(source_frames - 1, playing=False, final=True)
                            for _ in range(closing_frames):
                                encoder.stdin.write(final_png)
                            encoder.stdin.close()
                            if encoder.wait(timeout=60):
                                log.seek(0)
                                raise RuntimeError(log.read())
                        except BaseException:
                            encoder.kill()
                            encoder.wait()
                            log.seek(0)
                            print(log.read(), flush=True)
                            raise
                if errors:
                    raise RuntimeError(f"Browser errors: {errors}")
            finally:
                browser.close()

        if not args.preview:
            encoded = probe(temporary_video)
            stream = encoded["streams"][0]
            count = opening_frames + source_frames + closing_frames
            if (stream["width"] != WIDTH or stream["height"] != HEIGHT or Fraction(stream["r_frame_rate"]) != FPS
                    or int(stream["nb_frames"]) != count or stream["codec_name"] != "h264" or stream["pix_fmt"] != "yuv420p"
                    or stream["color_space"] != "bt709"):
                raise ValueError(f"Unexpected export: {encoded}")
            if samples[-1]["progress"] != 1000 or samples[-1]["chart_round"] != 19:
                raise ValueError("The final frame must show complete playback and round 19")
            subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(temporary_video),
                            "-map", "0:v:0", "-f", "null", "-"], check=True)
            temporary_video.replace(destination)

    poster.write_bytes(final_png)
    make_review(images, review)
    info = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "preview_only": args.preview,
        "capture": "Existing website DOM and SVG animation, reframed only in the recording browser",
        "resolution": [WIDTH, HEIGHT], "fps": FPS,
        "source_frames": source_frames, "source_duration": source_frames / FPS,
        "opening_hold_frames": opening_frames, "closing_hold_frames": closing_frames,
        "geometry": geometry, "source_sha256": source_hashes,
        "validation": {"decoded_source_frames_match": True, "chart_matches_media_clock": True,
                       "layout_fits_export": True, "browser_errors": errors},
        "samples": samples,
    }
    if not args.preview:
        info.update({"output": str(destination.relative_to(ROOT)) if destination.is_relative_to(ROOT) else str(destination),
                     "output_sha256": sha256(destination), "probe": encoded,
                     "duration": count / FPS, "output_frames": count})
        info["validation"]["full_export_decode"] = True
    report_path = report.with_name(destination.stem + "-preview-info.json") if args.preview else report
    report_path.write_text(json.dumps(info, indent=2) + "\n")
    print(f"{'Preview' if args.preview else 'Video'} ready: {review if args.preview else destination}", flush=True)
    print(f"Poster: {poster}\nValidation: {report_path}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--browser", default=shutil.which("google-chrome") or shutil.which("chromium"))
    parser.add_argument("--opening-hold", type=float, default=.5)
    parser.add_argument("--closing-hold", type=float, default=2)
    parser.add_argument("--preview", action="store_true", help="Capture nine review frames without encoding a video")
    args = parser.parse_args()
    for duration in (args.opening_hold, args.closing_hold):
        if not math.isfinite(duration) or duration < 0 or abs(round(duration * FPS) - duration * FPS) > .0001:
            parser.error("Holds must be nonnegative multiples of 1/30 second")
    if args.output.suffix.lower() != ".mp4":
        parser.error("--output must end in .mp4")
    if not args.browser:
        parser.error("Chrome/Chromium was not found; provide --browser /path/to/chrome")
    for program in ("ffmpeg", "ffprobe"):
        if not shutil.which(program):
            parser.error(f"{program} was not found on PATH")
    render(args)


if __name__ == "__main__":
    main()

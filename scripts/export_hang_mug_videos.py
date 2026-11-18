#!/usr/bin/env python3
"""Export synchronized Hang Mug corrections, a white chart, and a paired video.

Requires Playwright, Pillow, Chrome, FFmpeg, and the cached annotated demo frames.
Run render_hang_mug_rounds.py --annotations-only first, then this script.
The individual clips are 1440 × 1080; the combined clip is 2880 × 1080.
All exports are 30 fps, 395 frames / 13.167 seconds.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from PIL import Image, ImageDraw, ImageFont

from record_website_visualization import probe, preview_server, sha256
from update_hang_mug_chart import chart


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WORK = ROOT.parent / "Codegen_Blender_Visualization/data/correction_loop/work/hang-mug"
DEFAULT_OUTPUT = ROOT.parent / "Codegen_Blender_Visualization/data/correction_loop/exports/hang-mug"
WIDTH, HEIGHT, FPS = 1440, 1080, 30
HEAD, MOTION, TAIL = 15, 320, 60
COUNT = HEAD + MOTION + TAIL


def visualization_data(data):
    """Use the measured Dense Sampling baseline as a shared display anchor."""
    initial = next(s for s in data["series"] if s["id"] == "dense")["points"][0]
    anchor = {**initial, "visualization_only": True, "shared_from_series": "dense",
              "counts_origin": "Shared initial display anchor copied from Dense Sampling; not a separate UniKey evaluation"}
    return {**data, "visualization_note":
        "Both curves share Dense Sampling's measured 2k / 8% initial point. "
        "The UniKey anchor is for visualization only; its separate measured checkpoints start at 3k.",
        "series": [{**s, "points": [anchor, *s["points"]]} if s["id"] == "unikey" else s
                   for s in data["series"]]}


def curve_timing(data):
    """Grow through correction clips, then finish Dense Sampling in one second."""
    dense = next(s for s in data["series"] if s["id"] == "dense")
    unikey = next(s for s in data["series"] if s["id"] == "unikey")
    initial = dense["points"][0]["steps"]
    complete = next(p["steps"] for p in unikey["points"] if p["successes"] == p["trials"])
    segments, previous = [], initial
    for index, stage in enumerate(data["timeline"]):
        start, end = HEAD + round(stage["start"] * FPS), HEAD + round(stage["end"] * FPS) - 1
        target = stage["dataset_step"]
        segments.append({"demo_segment": index, "start_frame": start, "end_frame": end,
                         "from_step": previous, "to_step": target})
        if target >= complete:
            complete_frame = start + round((end - start) * (complete - previous) / (target - previous))
            break
        previous = target
    finish = complete_frame + FPS
    if finish >= COUNT:
        raise ValueError("The complete one-second Dense Sampling reveal must fit in the export")
    return {"initial_step": initial, "correction_segments": segments,
            "unikey_complete_step": complete, "unikey_complete_frame": complete_frame,
            "dense_final_step": dense["points"][-1]["steps"],
            "dense_finish_frame": finish, "dense_finish_duration_frames": FPS,
            "dense_finish_duration_seconds": 1.0}


def dataset_step(frame, timing):
    if frame >= timing["unikey_complete_frame"]:
        progress = min(1, (frame - timing["unikey_complete_frame"]) / FPS)
        return timing["unikey_complete_step"] + (timing["dense_final_step"] - timing["unikey_complete_step"]) * progress
    previous = timing["initial_step"]
    for segment in timing["correction_segments"]:
        if frame < segment["start_frame"]:
            return previous
        progress = min(1, (frame - segment["start_frame"]) / (segment["end_frame"] - segment["start_frame"]))
        previous = segment["from_step"] + (segment["to_step"] - segment["from_step"]) * progress
        if frame <= segment["end_frame"]:
            return previous
    return previous


def encoder_arguments(destination):
    return ["-an", "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-threads", "4",
            "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-colorspace", "bt709", "-movflags", "+faststart", str(destination)]


def check_video(path, width=WIDTH):
    result = probe(path)
    stream = result["streams"][0]
    if ((stream["width"], stream["height"]) != (width, HEIGHT)
            or int(stream["nb_frames"]) != COUNT or Fraction(stream["r_frame_rate"]) != FPS
            or stream["codec_name"] != "h264" or stream["pix_fmt"] != "yuv420p"
            or stream["color_space"] != "bt709"):
        raise ValueError(f"Unexpected video: {result}")
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"], check=True)
    return result


def render(args):
    from playwright.sync_api import sync_playwright

    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    work = args.work_dir.resolve()
    metadata = json.loads((work / "metadata.json").read_text())
    data_path = ROOT / "data/hang-mug-improvement.json"
    data = json.loads(data_path.read_text())
    if metadata["caption_native_fontsize"] != 48 or len(metadata["frames"]) != MOTION:
        raise ValueError("Run the complete dataset-step caption renderer first")
    if metadata["caption_labels"] != [s["label"] for s in data["timeline"]]:
        raise ValueError("Demo labels differ from the shared dataset-step timeline")
    frames = work / "frames"
    for index in range(1, MOTION + 1):
        if not (frames / f"frame_{index:06d}.png").is_file():
            raise FileNotFoundError(f"Annotated frame {index} is missing")
    timing = curve_timing(data)
    plot_data = visualization_data(data)
    review_frames = (0, *(s["end_frame"] for s in timing["correction_segments"]),
                     timing["dense_finish_frame"], COUNT - 1)
    previews = sorted({*review_frames, HEAD, timing["unikey_complete_frame"] + 1,
                       timing["unikey_complete_frame"] + FPS // 2,
                       *(s["start_frame"] for s in timing["correction_segments"]),
                       *((s["start_frame"] + s["end_frame"]) // 2 for s in timing["correction_segments"])})
    samples, errors = [], []
    line = output / "hang-mug-success-rate.mp4"
    demo = output / "hang-mug-corrective-demo.mp4"
    combined = output / "hang-mug-combined.mp4"
    svg = chart(plot_data, standalone=True)
    (output / "hang-mug-success-rate.svg").write_text(svg + "\n")
    (output / "hang-mug-plot-data.json").write_text(json.dumps(plot_data, indent=2) + "\n")

    with tempfile.TemporaryDirectory(prefix=".hang-mug-exports-", dir=output) as temporary:
        temporary = Path(temporary)
        line_temp, demo_temp, combined_temp = temporary / line.name, temporary / demo.name, temporary / combined.name
        with preview_server() as url, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=args.browser, headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--force-color-profile=srgb"])
            try:
                page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
                page.on("pageerror", lambda error: errors.append(str(error)))
                # Establish the local origin before set_content so embedded
                # website fonts load with the same origin as their stylesheet.
                page.route(url, lambda route: route.fulfill(content_type="text/html", body="<!doctype html>"))
                page.goto(url)
                page.unroute(url)
                page.set_content(f'''<!doctype html><html><head><base href="{url}">
                  <link rel="stylesheet" href="assets/site.css">
                  <style>html,body{{margin:0;width:1440px;height:1080px;overflow:hidden;background:#fff;--paper:#fff}}
                  video{{display:none}} *{{transition:none!important;animation:none!important}}</style>
                  </head><body><div id="iterations-hang-mug"><video muted></video>{svg}</div>
                  <script src="assets/round-improvement.js"></script></body></html>''', wait_until="load")
                page.evaluate("document.fonts.ready")
                typography = page.evaluate('''() => {
                  const node = document.querySelector('.round-chart-axis-title');
                  const style = getComputedStyle(node);
                  const font = [...document.fonts].find(face => face.family === 'UniKey Demo');
                  return {family: style.fontFamily, weight: style.fontWeight,
                    native_pixels: parseFloat(style.fontSize) * 1440 / 576, loaded: font.status};
                }''')
                if typography["native_pixels"] != 48 or typography["weight"] != "700" or typography["loaded"] != "loaded":
                    raise ValueError(f"Typography differs from corrective demo: {typography}")
                background = page.evaluate("getComputedStyle(document.body).backgroundColor")
                if background != "rgb(255, 255, 255)":
                    raise ValueError(f"Chart background is not white: {background}")
                anchors = page.evaluate('''() => [...document.querySelectorAll('[data-chart-series]')]
                  .map(node => JSON.parse(node.dataset.chartPoints)[0])''')
                if anchors != [[2000, 8], [2000, 8]]:
                    raise ValueError(f"Curves do not share the 2k / 8% anchor: {anchors}")

                def capture(index):
                    step = dataset_step(index, timing)
                    actual = page.evaluate('''step => {
                      const svg = document.querySelector('.round-improvement-plot');
                      svg.dispatchEvent(new CustomEvent('unikey:chart-seek', {detail: step}));
                      const layout = JSON.parse(svg.dataset.chartLayout);
                      // Keep the low-baseline labels clear of the x axis.
                      svg.querySelectorAll('[data-chart-label]').forEach(label => {
                        label.setAttribute('y', Math.min(Number(label.getAttribute('y')), layout.yBottom - 12));
                      });
                      // Reveal the 100% star only when its checkpoint is reached.
                      svg.querySelectorAll('[data-chart-series]').forEach(group => {
                        const best = group.querySelector('.round-chart-best');
                        if (best) {
                          const complete = JSON.parse(group.dataset.chartPoints).find(point => point[1] === 100);
                          best.setAttribute('visibility', step >= complete[0] ? 'visible' : 'hidden');
                        }
                      });
                      return Number(svg.dataset.step);
                    }''', step)
                    if abs(actual - step) > .001:
                        raise ValueError(f"Chart budget mismatch: frame {index}, {step}, {actual}")
                    samples.append({"output_frame": index, "time": index / FPS,
                                    "chart_dataset_step": actual,
                                    "demo_frame": max(1, min(MOTION, index - HEAD + 1))})
                    # Text must fit even while its labels move with each curve.
                    clipped = page.evaluate('''() => [...document.querySelectorAll('svg text')]
                      .filter(n => n.getAttribute('visibility') !== 'hidden').filter(n => {
                        const r = n.getBoundingClientRect();
                        return r.left < -1 || r.top < -1 || r.right > 1441 || r.bottom > 1081;
                      }).map(n => n.textContent)''')
                    if clipped:
                        raise ValueError(f"Clipped labels: {clipped}")
                    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                    png = page.screenshot(type="png", animations="allow")
                    if index in previews:
                        path = output / "hang-mug-preview" / f"line-{index:03d}.png"
                        path.parent.mkdir(exist_ok=True)
                        path.write_bytes(png)
                    return png

                if args.preview:
                    for index in previews:
                        capture(index)
                        print(f"Preview {index}: dataset step {samples[-1]['chart_dataset_step']:g}", flush=True)
                else:
                    with (temporary / "demo.log").open("w+") as demo_log, (temporary / "line.log").open("w+") as line_log:
                        demo_command = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-framerate", str(FPS),
                            "-i", str(frames / "frame_%06d.png"), "-vf",
                            f"tpad=start={HEAD}:stop={TAIL}:start_mode=clone:stop_mode=clone,scale=out_color_matrix=bt709:out_range=tv,setsar=1",
                            *encoder_arguments(demo_temp)]
                        demo_encoder = subprocess.Popen(demo_command, stderr=demo_log)
                        line_command = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "image2pipe",
                            "-framerate", str(FPS), "-c:v", "png", "-i", "pipe:0", "-vf",
                            "scale=out_color_matrix=bt709:out_range=tv,setsar=1", *encoder_arguments(line_temp)]
                        line_encoder = subprocess.Popen(line_command, stdin=subprocess.PIPE, stderr=line_log)
                        try:
                            previous_step, png = None, None
                            for index in range(COUNT):
                                step = dataset_step(index, timing)
                                if step != previous_step or index in previews:
                                    png = capture(index)
                                else:
                                    samples.append({"output_frame": index, "time": index / FPS,
                                        "chart_dataset_step": step, "demo_frame": max(1, min(MOTION, index - HEAD + 1))})
                                line_encoder.stdin.write(png)
                                previous_step = step
                                if (index + 1) % 30 == 0 or index == COUNT - 1:
                                    print(f"Exported {index+1}/{COUNT} synchronized frames", flush=True)
                            line_encoder.stdin.close()
                            for encoder, log in ((line_encoder, line_log), (demo_encoder, demo_log)):
                                if encoder.wait(timeout=60):
                                    log.seek(0)
                                    raise RuntimeError(log.read())
                        except BaseException:
                            for encoder in (line_encoder, demo_encoder):
                                if encoder.poll() is None:
                                    encoder.kill()
                                encoder.wait()
                            for log in (line_log, demo_log):
                                log.seek(0)
                                print(log.read(), flush=True)
                            raise
                if errors:
                    raise ValueError(f"Browser errors: {errors}")
            finally:
                browser.close()
        if not args.preview:
            probes = {"line": check_video(line_temp), "demo": check_video(demo_temp)}
            subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(demo_temp), "-i", str(line_temp), "-filter_complex_threads", "1",
                "-filter_complex", "[0:v][1:v]hstack=inputs=2[paired]", "-map", "[paired]",
                *encoder_arguments(combined_temp)], check=True)
            probes["combined"] = check_video(combined_temp, width=2 * WIDTH)
            line_temp.replace(line)
            demo_temp.replace(demo)
            combined_temp.replace(combined)

    final_image = output / "hang-mug-preview" / f"line-{COUNT - 1:03d}.png"
    shutil.copyfile(final_image, output / "hang-mug-success-rate-poster.png")
    shutil.copyfile(frames / "frame_000320.png", output / "hang-mug-corrective-demo-poster.png")
    poster = Image.new("RGB", (WIDTH * 2, HEIGHT), "white")
    with Image.open(frames / "frame_000320.png") as left, Image.open(final_image) as right:
        poster.paste(left, (0, 0))
        poster.paste(right, (WIDTH, 0))
    poster.save(output / "hang-mug-combined-poster.png")
    # Show the common start, each completed correction, and the one-second finish.
    review = Image.new("RGB", (1440, 575 * len(review_frames)), "white")
    draw = ImageDraw.Draw(review)
    font = ImageFont.truetype("DejaVuSans.ttf", 20)
    for row, index in enumerate(review_frames):
        demo_frame = max(1, min(MOTION, index - HEAD + 1))
        for column, path in enumerate((frames / f"frame_{demo_frame:06d}.png", output / "hang-mug-preview" / f"line-{index:03d}.png")):
            image = Image.open(path).convert("RGB").resize((720, 540), getattr(Image, "Resampling", Image).LANCZOS)
            review.paste(image, (column * 720, row * 575 + 30))
        draw.text((10, row * 575 + 3), f"{index/FPS:.3f}s   demo frame {demo_frame}   chart step {dataset_step(index,timing)/1000:g}k", font=font, fill="#303630")
    review.save(output / "hang-mug-review.png")
    report = {"created_at": datetime.now(timezone.utc).isoformat(), "preview_only": args.preview,
        "fps": FPS, "resolution": [WIDTH, HEIGHT], "combined_resolution": [WIDTH * 2, HEIGHT],
        "combined_layout": ["corrective_demo", "success_rate_plot"], "background": "#ffffff",
        "frame_count": COUNT, "duration": COUNT / FPS, "curve_timing": timing,
        "source_motion_frames": MOTION, "opening_hold_frames": HEAD, "closing_hold_frames": TAIL,
        "font": typography, "demo_caption_labels": metadata["caption_labels"],
        "shared_initial_point": {"steps": 2000, "success_rate": .08, "source_series": "dense",
                                 "unikey_visualization_only": True},
        "series": {s["id"]: {"points": len(s["points"]), "first_step": s["points"][0]["steps"],
                    "last_step": s["points"][-1]["steps"]} for s in data["series"]},
        "source_directory": "robo02:/local/robopil/yuan/scripts/main_figure_v2/ACT_hang_mug",
        "source_version": data["source_version"], "sample_size_origin": data["sample_size_origin"],
        "source_sha256": {str(p.relative_to(ROOT)): sha256(p) for p in [data_path, Path(__file__).resolve(),
                           ROOT / "assets/site.css", ROOT / "assets/round-improvement.js", ROOT / "assets/fonts/dejavu-sans-bold.woff2"]},
        "validation": {"font_matches_demo": True, "labels_unclipped": True, "budget_samples_match": True,
                       "white_background": True, "shared_initial_anchor": True,
                       "dense_finish_duration_frames": timing["dense_finish_frame"] - timing["unikey_complete_frame"],
                       "browser_errors": errors, "full_video_decode": not args.preview}, "samples": samples}
    if not args.preview:
        report["outputs"] = {name: {"file": path.name, "sha256": sha256(path), "probe": probes[name]}
                             for name, path in (("line", line), ("demo", demo), ("combined", combined))}
    report_path = output / ("hang-mug-preview.json" if args.preview else "hang-mug-render-info.json")
    report_path.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{'Preview' if args.preview else 'Three videos'} ready in {output}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK)
    parser.add_argument("--browser", default=shutil.which("google-chrome") or shutil.which("chromium"))
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    if not args.browser:
        parser.error("Install Chrome/Chromium or pass --browser")
    render(args)


if __name__ == "__main__":
    main()

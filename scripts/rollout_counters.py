"""Match the baked Hang Mug captions to Pack Battery's lettering and make an optional clock."""

from pathlib import Path
import subprocess

import cv2
import numpy as np


# Native coordinates in a 1920 × 1080 feed of the original four-task grid.
X, W, H = 1110, 810, 184
CLOCK_W, CLOCK_H = 320, 96


def crop_frames(source, folder, name, x, y, fmt, channels):
    path = folder / f"{name}.raw"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-threads", "4", "-i", str(source),
                    "-an", "-filter_threads", "1", "-vf", f"crop={W}:{H}:{x}:{y}",
                    "-pix_fmt", fmt, "-f", "rawvideo", str(path)], check=True)
    shape = (-1, H, W, channels) if channels > 1 else (-1, H, W)
    return np.memmap(path, dtype=np.uint8, mode="r").reshape(shape)


def count_changes(gray, final_count):
    # The fixed digit window changes only at a count transition. Normalize for
    # the two brief exposure changes in the mug recording before comparing.
    samples = gray[:, 15:86:2, 682:798:2]
    white = np.percentile(samples[:, ::2, ::2], 80, axis=(1, 2))
    ink = samples < white[:, None, None] * .47
    changes = np.count_nonzero(ink[1:] != ink[:-1], axis=(1, 2)) > 80
    starts = np.r_[0, np.flatnonzero(changes) + 1]
    if len(starts) != final_count + 1:
        raise ValueError(f"Found {len(starts)} different readings, expected {final_count + 1}")
    return starts


def lettering(crop, lines):
    """Recover the coverage of black glyphs against the light wall behind them."""
    alpha = np.zeros((H, W), np.float32)
    for left, right, top, bottom in lines:
        section = crop[:, left:right].astype(np.float32)
        above = np.median(section[top-5:top-1], axis=0)
        below = np.median(section[bottom+1:bottom+5], axis=0)
        t = np.linspace(0., 1., bottom - top, dtype=np.float32)[:, None]
        background = above * (1 - t) + below * t
        ink = np.clip(1 - section[top:bottom] / np.maximum(background, 1), 0, 1)
        ink[ink < .055] = 0
        alpha[top:bottom, left:right] = ink
    return alpha


def exemplars(gray, starts, first_line, second_line):
    samples = []
    for count, (begin, end) in enumerate(zip(starts, [*starts[1:], len(gray)])):
        indexes = np.linspace(begin, end - 1, min(11, end - begin), dtype=int)
        median = np.median(gray[indexes], axis=0).astype(np.float32)
        lines = [first_line, second_line] if count else [first_line]
        samples.append(lettering(median, lines))
    return samples


def clock_tiles(reference, frames, clock_path):
    # Lift the numerals and colon from the same single-digit captions that
    # supply the new mug labels. This also preserves the original digit shapes.
    digits = []
    for count in range(10):
        offset = 3 if count == 0 else 0  # the original zero caption sits 3 px left
        digits.append(reference[count][14:89, 750-offset:794-offset].copy())
    colon = reference[1][14:89, 712:731]

    # A translucent plate keeps the shared clock legible as the arm passes.
    plate = np.zeros((CLOCK_H, CLOCK_W), np.uint8)
    cv2.rectangle(plate, (10, 0), (CLOCK_W-11, CLOCK_H-1), 215, -1)
    cv2.rectangle(plate, (0, 10), (CLOCK_W-1, CLOCK_H-11), 215, -1)
    for x in (10, CLOCK_W-11):
        for y in (10, CLOCK_H-11):
            cv2.circle(plate, (x, y), 10, 215, -1, cv2.LINE_AA)
    icon = np.zeros_like(plate)
    cv2.circle(icon, (45, 48), 25, 255, 5, cv2.LINE_AA)
    cv2.polylines(icon, [np.int32([[45, 30], [45, 48], [57, 55]])], False, 255, 5, cv2.LINE_AA)
    with clock_path.open("wb") as out:
        for seconds in range(frames):  # 30 fps at 30× gives one real second per frame.
            minutes, sec = divmod(seconds, 60)
            ink = icon.astype(np.float32) / 255
            x = 87
            for c in f"{minutes:02d}:{sec:02d}":
                glyph = colon if c == ":" else digits[int(c)]
                ink[7:82, x:x+glyph.shape[1]] = glyph
                x += glyph.shape[1] + 2
            opacity = plate / 255 * (1 - ink) + ink
            pixel = np.rint(248 * (opacity - ink) / np.maximum(opacity, .001)).astype(np.uint8)
            tile = cv2.cvtColor(pixel, cv2.COLOR_GRAY2BGRA)
            tile[:, :, 3] = np.rint(255 * opacity).astype(np.uint8)
            out.write(tile.tobytes())


def prepare(source: Path, folder: Path, frames: int):
    cv2.setNumThreads(1)
    mug = crop_frames(source, folder, "mug", X, 0, "bgr24", 3)
    battery = crop_frames(source, folder, "battery", 1920 + X, 1080, "gray", 1)
    if len(mug) != frames or len(battery) != frames:
        raise ValueError("Caption crops do not cover the full rollout")
    gray = np.stack([cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) for frame in mug])
    starts = count_changes(gray, 56)
    old = exemplars(gray, starts, (207, 763, 15, 77), (170, 799, 86, 146))
    reference = exemplars(battery, count_changes(battery, 73),
                          (147, 796, 17, 89), (64, 797, 99, 170))
    masks = [cv2.dilate((alpha > .10).astype("uint8"),
                         cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))) for alpha in old]
    patch = folder / "corrected.bgr"
    with patch.open("wb") as out:
        for count, (start, end) in enumerate(zip(starts, [*starts[1:], len(gray)])):
            transmission = 1 - reference[count][:, :, None]
            for frame in mug[start:end]:
                clean = cv2.inpaint(frame, masks[count], 3, cv2.INPAINT_TELEA)
                out.write(np.rint(clean * transmission).astype(np.uint8).tobytes())
    clock = folder / "clock.bgra"
    clock_tiles(reference, frames, clock)
    return patch, clock, starts.tolist()

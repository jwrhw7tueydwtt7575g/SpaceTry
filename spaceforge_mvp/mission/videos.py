"""Deterministic, offline flight-map clips made from recorded telemetry.

The MP4 stream is RGB pixels piped to the local imageio-ffmpeg encoder. Only
fixed arguments and generated local filenames reach it. A small animated GIF
is available on machines without a working H.264 encoder.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import random
import re
import tempfile
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .avatars import AVATARS

W, H, FPS = 800, 448, 16
VIDEO_NAME = re.compile(r"attempt-[1-9][0-9]{0,2}\.(?:mp4|gif|jpg)")
MOON = (143, 143, 154)
MARS = (181, 76, 40)
EARTH = (31, 97, 177)
WHITE, DIM, ORANGE, MINT = "#f7faff", "#a0b7ce", "#ff9c58", "#6befd1"


def highlights(episodes):
    """Only call a clip a success if it was one."""
    good = [ep for ep in episodes if ep["success"]]
    bad = [ep for ep in episodes if not ep["success"]]
    result = []
    if good:
        result.append(("Best success", max(good, key=lambda e: e["reward"])))
    if bad:
        worst = min(bad, key=lambda e: e["reward"])
        best = max(bad, key=lambda e: e["reward"])
        if not good and best["attempt"] != worst["attempt"]:
            result.append(("Best attempt", best))
        result.append(("Worst failure", worst))
    return result


@lru_cache(maxsize=24)
def font(size, bold=False):
    try:
        return ImageFont.truetype("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", size)
    except OSError:
        return ImageFont.load_default(size=size)


def _background(key, seed):
    color = {"earth": EARTH, "moon": MOON, "mars": MARS}[key]
    rng = random.Random(seed)
    y, x = np.mgrid[:H, :W]
    edge = 322 + (x-232)**2/2900 + x*.013
    albedo = np.array(color)
    noise = np.random.default_rng(seed).normal(0., 1., (H, W))
    relief = np.array(Image.fromarray((noise*30+128).clip(0, 255).astype("uint8")).resize(
        (W//5, H//5)).resize((W, H), Image.Resampling.BICUBIC))
    base = np.array([5, 9, 21]) + (y/H)[:, :, None]*[7, 14, 28]
    light = np.exp(-np.abs(edge-y)/18)
    terrain = albedo * np.clip(1-.001*x + .029*(relief.astype(float)-128)+noise*.057, .17, 1.27)[:, :, None]
    bg = np.where((y<edge)[:, :, None], base, terrain*.57)
    bg += light[:, :, None] * (albedo*.52 + 17)
    image = Image.fromarray(np.clip(bg, 0, 255).astype("uint8"))
    draw = ImageDraw.Draw(image)
    for _ in range(450):
        x, y = rng.randrange(W), rng.randrange(327)
        val = rng.randrange(41, 188)
        draw.point((x, y), (val, val, val+39))
    draw.line([(x, int(edge[0, x])) for x in range(W)], tuple(int(min(c*1.25+47, 255)) for c in color), 2)
    return image


def _vehicle(design, frame, progress):
    image = Image.new("RGBA", (112, 112))
    draw = ImageDraw.Draw(image)
    primary, trim, accent = (design[k] for k in ("primary", "secondary", "accent"))
    tip = 19 if design["nose"] in ("needle", "ogive") else 27
    width = 7 if design["nose"] in ("needle", "ogive", "facet") else 10
    if frame.get("thrust", 0) > 0:
        draw.polygon([(48, 78), (64, 78), (56, int(103+math.sin(progress*140)*4))], design["plume"])
        draw.polygon([(51, 78), (61, 78), (56, 97)], WHITE)
    for side in (-1, 1):
        reach = 25 if design["fins"] in ("delta", "array", "cranked") else 18
        draw.polygon([(56+side*width, 48), (56+side*reach, 74), (56, 68)], primary)
        draw.line([(56+side*reach, 74), (56, 68)], accent, 3)
    draw.rounded_rectangle((47, 69, 65, 80), 2, "#8f9fb4")
    draw.rounded_rectangle((56-width, 33, 56+width, 72), 4, primary)
    draw.polygon([(56, tip), (56+width, 37), (56-width, 37)], primary)
    draw.ellipse((51, 33, 61, 46), trim, "#95b5d6", 1)
    for y in (50, 63):
        draw.line((56-width, y, 56+width, y), accent, 3)
    return image.rotate(-frame["tilt"], Image.Resampling.BICUBIC)


def _sample(frames, t):
    high = next((i for i, f in enumerate(frames) if f["t"] >= t), len(frames)-1)
    a, b = frames[max(0, high-1)], frames[high]
    blend = min(1., (t-a["t"])/max(.001, b["t"]-a["t"]))
    result = dict(b if blend >= 1 else a)
    for key in ("alt", "speed", "fuel", "health", "range_m"):
        if a.get(key) is not None and b.get(key) is not None:
            result[key] = a[key] + blend*(b[key]-a[key])
    result["tilt"] = a["tilt"]+blend*((b["tilt"]-a["tilt"]+180) % 360-180)
    return result


class Clip:
    def __init__(self, scene, episode):
        self.episode = episode
        self.frames = episode["frames"]
        self.duration = self.frames[-1]["t"]
        self.docking = scene.kind == "docking"
        self.kind = scene.kind
        self.peak = max(1, max(f["alt"] for f in self.frames), scene.target_altitude_m)
        self.design = {**AVATARS[scene.spec.avatar], **scene.spec.rocket_livery}
        self.background = _background(scene.body.key, scene.spec.seed)
        draw = ImageDraw.Draw(self.background)
        draw.rounded_rectangle((22, 20, 778, 73), 12, "#0f1a2c", "#263956")
        draw.text((38, 35), "SpaceForge", WHITE, font(18, True))
        draw.text((171, 37), self.design["name"]+"  /  "+scene.body.name.upper(), ORANGE, font(15, True))
        draw.text((760, 35), f"ATTEMPT {episode['attempt']:02d}    {episode['reward']:+.1f} pts",
                  WHITE, font(17, True), anchor="ra")
        if self.docking:
            for x in (628, 697):
                draw.rectangle((x, 188, x+48, 215), "#154780", "#71b4f0", 2)
                for i in range(4):
                    draw.line((x+i*12, 188, x+i*12, 215), "#97b4c4")
            draw.rounded_rectangle((675, 170, 698, 231), 5, "#bec9d4", "#e59c73", 3)
            draw.rectangle((664, 196, 679, 208), MINT)
        elif self.kind == "landing":
            draw.ellipse((655, 308, 752, 324), "#142731", MINT, 4)
            draw.text((695, 291), "H", WHITE, font(14, True))
        else:
            for x in range(50, 746, 16):
                draw.line((x, 126, x+9, 126), MINT, 2)
        self.path = [self.position(f, f["t"]/max(.01, self.duration)) for f in self.frames]
        draw.line(self.path, "#415877", 1)

    def position(self, f, u):
        if self.docking:
            return (int(625 - min(1., (f.get("range_m") or 0.) / 20.)*531), int(202-30*(1-u)))
        return int(82+621*u), int(287-161*max(0, f["alt"])/self.peak)

    def render(self, u):
        image = self.background.copy()
        draw = ImageDraw.Draw(image)
        t = self.duration * u
        f = _sample(self.frames, t)
        x, y = self.position(f, u)
        trail = [xy for i, xy in enumerate(self.path) if self.frames[i]["t"]<=t]
        draw.line(trail+[(x, y)], "#73ddeb", 3)
        image.paste(ship := _vehicle(self.design, f, u), (x-56, y-56), ship)
        draw.text((40, 88), f"T+ {t:05.1f} s    {f['phase']}", WHITE, font(16, True))
        event = next((e for e in reversed(self.episode["events"]) if 0 <= t-e["t"] < max(3, .1*self.duration)), None)
        if u >= .91:
            label = self.episode["outcome_label"]
            color = MINT if self.episode["success"] else ORANGE
            draw.rounded_rectangle((192, 270, 608, 312), 12, "#0b1427", color)
            draw.text((400, 291), label, color, font(17, True), anchor="mm")
        elif event:
            draw.text((754, 89), event["label"], ORANGE, font(15, True), anchor="ra")
        draw.rounded_rectangle((22, 352, 778, 429), 12, "#0d182a", "#2d445d")
        value = f"{f['range_m']:.2f} m" if self.docking else f"{f['alt']/1000:.2f} km"
        fields = [("PORT RANGE" if self.docking else "ALTITUDE", value),
                  ("SPEED", f"{f['speed']:.3f} m/s" if self.docking else f"{f['speed']:.1f} m/s"),
                  ("FUEL", f"{f['fuel']:.0%}"), ("HULL", f"{f['health']:.0%}")]
        for i, (name, val) in enumerate(fields):
            draw.text((46+i*194, 364), name, DIM, font(12, True))
            draw.text((46+i*194, 384), val, WHITE, font(21, True))
        draw.line((39, 418, 39+722*u, 418), ORANGE, 3)
        return image

def _write_mp4(path: Path, clip: Clip, cancelled):
    from imageio_ffmpeg import write_frames

    size = (1280,720) if clip.hd else (W,H)
    writer = write_frames(str(path), size, fps=FPS, codec="libx264", quality=6,
                          ffmpeg_timeout=12,
                          output_params=["-threads", "2", "-preset", "veryfast",
                                         "-movflags", "+faststart"])
    try:
        writer.send(None)
        for i in range(6*FPS):
            if cancelled():
                raise InterruptedError
            image=clip.render(min(1., i/(5.4*FPS)))
            if clip.hd:image=image.resize(size,Image.Resampling.LANCZOS)
            writer.send(image.tobytes())
    finally:
        writer.close()
    with path.open("rb") as fp:
        if path.stat().st_size < 1024 or fp.read(8)[4:] != b"ftyp":
            raise OSError("No playable MP4 was produced")


def _write_gif(path: Path, clip: Clip, cancelled):
    frames = []
    for index in range(36):
        if cancelled():
            raise InterruptedError
        img = clip.render(min(1., index/32)).resize((480, 269), Image.Resampling.BILINEAR)
        frames.append(img.quantize(128, method=Image.Quantize.FASTOCTREE))
    frames[0].save(path, save_all=True, append_images=frames[1:], loop=0, duration=170, optimize=False)


def render_video(directory: Path, scene, episode, label: str, cancelled=lambda: False, hd=False):
    if directory.is_symlink():
        raise ValueError("Invalid video directory")
    directory.mkdir(parents=True, exist_ok=True)
    attempt = int(episode["attempt"])
    stem = f"attempt-{attempt}"
    thumb = f"{stem}.jpg"
    clip = Clip(scene, episode)
    clip.hd=hd
    with tempfile.TemporaryDirectory(dir=directory, prefix=".encoding-") as work:
        folder = Path(work)
        clip.render(.58).save(folder / thumb, quality=87)
        filename = f"{stem}.mp4"
        try:
            _write_mp4(folder / filename, clip, cancelled)
            mime = "video/mp4"
        except InterruptedError:
            raise
        except (ImportError, OSError, RuntimeError, ValueError):
            filename = f"{stem}.gif"
            _write_gif(folder / filename, clip, cancelled)
            mime = "image/gif"
        os.replace(folder / thumb, directory / thumb)
        os.replace(folder / filename, directory / filename)
    return {"hd":bool(hd and mime=="video/mp4"),"name": filename, "thumbnail": thumb, "mime_type": mime, "label": label,
            "attempt": attempt, "success": episode["success"], "reward": episode["reward"],
            "outcome": episode["outcome_label"], "duration_s": 6 if mime == "video/mp4" else 6.12}

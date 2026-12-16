"""Agent 3: Editor. Voiceover (edge-tts) + stock footage (Pexels) + optional talking character + captions -> MP4."""
import asyncio
import math
import os
import random
import re
import textwrap
from pathlib import Path

import edge_tts
import numpy as np
import requests
from moviepy import (
    AudioFileClip,
    ColorClip,
    CompositeVideoClip,
    ImageClip,
    VideoFileClip,
    concatenate_videoclips,
    vfx,
)
from PIL import Image, ImageDraw, ImageFont

from llm import ask_json

FORMATS = {"long": (1920, 1080), "short": (1080, 1920)}
FPS = 24


def _size(fmt: str):
    """720p by default (about 2x faster to render). Set VIDEO_QUALITY=1080 in .env for full HD."""
    if os.getenv("VIDEO_QUALITY", "720").strip() == "1080":
        return FORMATS[fmt]
    return (1280, 720) if fmt == "long" else (720, 1280)


# ---------- assets ----------
FALLBACK_VOICES = ["en-US-AriaNeural", "en-US-GuyNeural", "en-GB-RyanNeural"]
_edge_ok = True  # set to False once the online voice has failed, so later scenes skip the retries


def _tts(text: str, path: Path):
    """Voiceover. Retries and other voices first; on a Mac, falls back to the built-in 'say' voice."""
    import shutil
    import subprocess
    import time

    global _edge_ok
    voice = os.getenv("TTS_VOICE", "en-US-AndrewNeural")
    voices = [voice] + [v for v in FALLBACK_VOICES if v != voice]
    last = None
    for attempt in range(3 if _edge_ok else 0):
        for v in voices:
            try:
                asyncio.run(edge_tts.Communicate(text, v).save(str(path)))
                if path.exists() and path.stat().st_size > 1000:
                    time.sleep(0.3)  # be gentle with the free service
                    return
            except Exception as e:
                last = e
        print(f"  (voice service refused, retrying {attempt + 1}/3...)")
        time.sleep(3 * (attempt + 1))
    _edge_ok = False  # stop retrying the online voice for the rest of this run
    if shutil.which("say"):  # macOS built-in voice, works offline
        import imageio_ffmpeg

        print("  (online voice unavailable; using the Mac's built-in voice)")
        aiff = path.with_suffix(".aiff")
        subprocess.run(["say", "-o", str(aiff), text], check=True)
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(aiff), str(path)], check=True)
        return
    if shutil.which("espeak-ng"):  # Linux servers: robotic but always works
        import imageio_ffmpeg

        print("  (online voice unavailable; using espeak-ng)")
        wav = path.with_suffix(".wav")
        subprocess.run(["espeak-ng", "-v", "en-us", "-s", "155", "-w", str(wav), text], check=True)
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(wav), str(path)], check=True)
        return
    raise RuntimeError(f"Text-to-speech failed after retries: {last}")


def _clean_video(path: Path) -> Path:
    """Keep only the video stream. Some stock files carry timecode/data tracks that moviepy can't parse."""
    import subprocess

    import imageio_ffmpeg

    tmp = path.with_name(path.stem + "_clean.mp4")
    try:
        r = subprocess.run(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(path), "-map", "0:v:0", "-an", "-c", "copy", str(tmp)],
            capture_output=True,
            timeout=120,
        )
        if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            tmp.replace(path)
    except Exception as e:
        print(f"  (could not clean {path.name}: {e})")
    return path


def _download(url: str, dest: Path) -> Path:
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    dest.write_bytes(r.content)
    if dest.suffix.lower() == ".mp4":
        _clean_video(dest)
    return dest


def _pexels(query: str, fmt: str, dest_stem: Path):
    """Return a downloaded video (preferred) or photo path for the query, or None."""
    key = os.getenv("PEXELS_API_KEY")
    if not key:
        return None
    headers = {"Authorization": key}
    orientation = "landscape" if fmt == "long" else "portrait"
    target_w = 1920 if fmt == "long" else 1080
    try:
        r = requests.get(
            "https://api.pexels.com/videos/search",
            headers=headers,
            params={"query": query, "per_page": 8, "orientation": orientation},
            timeout=30,
        )
        r.raise_for_status()
        vids = r.json().get("videos", [])
        if vids:
            v = random.choice(vids[:5])
            files = [f for f in v["video_files"] if f.get("file_type") == "video/mp4" and f.get("width")]
            if files:
                best = min(files, key=lambda f: abs(f["width"] - target_w))
                return _download(best["link"], dest_stem.with_suffix(".mp4"))
        r = requests.get(
            "https://api.pexels.com/v1/search",
            headers=headers,
            params={"query": query, "per_page": 5, "orientation": orientation},
            timeout=30,
        )
        r.raise_for_status()
        photos = r.json().get("photos", [])
        if photos:
            return _download(random.choice(photos)["src"]["large2x"], dest_stem.with_suffix(".jpg"))
    except Exception as e:
        print(f"  (pexels '{query}' failed: {e})")
    return None


def _pixabay(query: str, fmt: str, dest_stem: Path):
    """Free alternative to Pexels: returns a downloaded video (preferred) or photo, or None."""
    key = os.getenv("PIXABAY_API_KEY")
    if not key:
        return None
    try:
        r = requests.get(
            "https://pixabay.com/api/videos/",
            params={"key": key, "q": query[:100], "per_page": 10, "safesearch": "true"},
            timeout=30,
        )
        r.raise_for_status()
        hits = r.json().get("hits", [])
        if hits:
            v = random.choice(hits[:5])["videos"]
            for size in ("medium", "small", "large"):
                if v.get(size, {}).get("url"):
                    return _download(v[size]["url"], dest_stem.with_suffix(".mp4"))
        r = requests.get(
            "https://pixabay.com/api/",
            params={
                "key": key,
                "q": query[:100],
                "image_type": "photo",
                "orientation": "horizontal" if fmt == "long" else "vertical",
                "per_page": 10,
                "safesearch": "true",
            },
            timeout=30,
        )
        r.raise_for_status()
        hits = r.json().get("hits", [])
        if hits:
            return _download(random.choice(hits[:5])["largeImageURL"], dest_stem.with_suffix(".jpg"))
    except Exception as e:
        print(f"  (pixabay '{query}' failed: {e})")
    return None


def _stock(query: str, fmt: str, dest_stem: Path):
    """Try Pexels, then Pixabay. Returns None (plain background) if neither key works."""
    return _pexels(query, fmt, dest_stem) or _pixabay(query, fmt, dest_stem)


# ---------- drawing ----------
def _font(size: int):
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def _caption_strip(text: str, W: int, H: int):
    """Return (rgba array, height) for a caption bar the full width of the frame."""
    size = int(H * 0.045) if W > H else int(H * 0.03)
    font = _font(size)
    lines = textwrap.wrap(text, max(12, int(W * 0.8 / (size * 0.58))))
    lh = int(size * 1.3)
    pad = 22
    bar_h = lh * len(lines) + pad * 2
    img = Image.new("RGBA", (W, bar_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([int(W * 0.06), 0, int(W * 0.94), bar_h - 1], radius=18, fill=(0, 0, 0, 150))
    for i, line in enumerate(lines):
        w = d.textlength(line, font=font)
        d.text(((W - w) / 2, pad + i * lh), line, font=font, fill=(255, 255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0, 255))
    return np.array(img), bar_h


def _captions(narration: str, dur: float, W: int, H: int, top: bool):
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", narration.strip()) if s]
    total = sum(len(s) for s in sentences) or 1
    layers, t = [], 0.0
    for s in sentences:
        d = dur * len(s) / total
        arr, bar_h = _caption_strip(s, W, H)
        y = int(H * 0.06) if top else int(H * 0.86) - bar_h
        layers.append(ImageClip(arr).with_start(t).with_duration(d).with_position((0, y)))
        t += d
    return layers


def _background(path, dur: float, W: int, H: int):
    if path and Path(path).suffix.lower() in (".mp4", ".mov", ".webm"):
        try:
            c = VideoFileClip(str(path)).without_audio()
        except Exception as e:
            print(f"  (could not read {Path(path).name}: {str(e)[:80]}; using a plain background)")
            return ColorClip((W, H), color=(20, 24, 38), duration=dur)
        c = c.with_effects([vfx.Loop(duration=dur)]) if c.duration < dur else c.subclipped(0, dur)
    elif path:
        c = ImageClip(str(path)).with_duration(dur)
    else:
        return ColorClip((W, H), color=(20, 24, 38), duration=dur)
    s = max(W / c.w, H / c.h)
    c = c.resized((math.ceil(c.w * s), math.ceil(c.h * s)))
    return c.cropped(x_center=c.w / 2, y_center=c.h / 2, width=W, height=H)


def _character_layers(audio_path: Path, dur: float, W: int, H: int, char_dir):
    """Mouth-flap animation: swap idle.png / talk.png depending on voice loudness."""
    idle, talk = Path(char_dir) / "idle.png", Path(char_dir) / "talk.png"
    if not (idle.exists() and talk.exists()):
        return []
    a = AudioFileClip(str(audio_path))
    arr = a.to_soundarray(fps=16000)
    a.close()
    mono = arr.mean(axis=1) if arr.ndim > 1 else arr
    step_s = 0.08
    step = int(16000 * step_s)
    n = int(np.ceil(len(mono) / step))
    rms = np.array([np.sqrt(np.mean(mono[i * step:(i + 1) * step] ** 2) + 1e-12) for i in range(n)])
    talking = rms > max(rms.max() * 0.25, 1e-4)

    target_h = int(H * 0.40)

    def load(p):
        im = Image.open(p).convert("RGBA")
        r = target_h / im.height
        return np.array(im.resize((max(1, int(im.width * r)), target_h)))

    imgs = {False: load(idle), True: load(talk)}
    pos = (int(W * 0.04), H - target_h - int(H * 0.04))
    layers, i = [], 0
    while i < n:
        j = i
        while j < n and talking[j] == talking[i]:
            j += 1
        t0, t1 = i * step_s, min(j * step_s, dur)
        if t1 > t0:
            layers.append(ImageClip(imgs[bool(talking[i])]).with_start(t0).with_duration(t1 - t0).with_position(pos))
        i = j
    return layers


def build_scene(narration: str, audio_path: Path, bg_path, W: int, H: int, char_dir=None):
    audio = AudioFileClip(str(audio_path))
    dur = audio.duration
    layers = [_background(bg_path, dur, W, H)]
    char = _character_layers(audio_path, dur, W, H, char_dir) if char_dir else []
    layers += char
    layers += _captions(narration, dur, W, H, top=bool(char))
    return CompositeVideoClip(layers, size=(W, H)).with_duration(dur).with_audio(audio)


def _thumbnail(video_path: Path, text: str, out: Path):
    clip = VideoFileClip(str(video_path))
    frame = clip.get_frame(min(1.0, clip.duration / 2))
    clip.close()
    im = Image.fromarray(frame).convert("RGB")
    s = max(1280 / im.width, 720 / im.height)
    im = im.resize((math.ceil(im.width * s), math.ceil(im.height * s)))
    l, t = (im.width - 1280) // 2, (im.height - 720) // 2
    im = im.crop((l, t, l + 1280, t + 720))
    dark = Image.new("RGB", im.size, (0, 0, 0))
    im = Image.blend(im, dark, 0.35)
    d = ImageDraw.Draw(im)
    font = _font(110)
    lines = textwrap.wrap(text.upper(), 14)
    y = 360 - (len(lines) * 130) // 2
    for line in lines:
        w = d.textlength(line, font=font)
        d.text(((1280 - w) / 2, y), line, font=font, fill=(255, 230, 0), stroke_width=6, stroke_fill=(0, 0, 0))
        y += 130
    im.save(out, quality=90)
    return out


# ---------- public API ----------
def make_video(script: dict, workdir: Path, fmt: str = "long"):
    """Render the script to workdir/final.mp4 and workdir/thumbnail.jpg."""
    W, H = _size(fmt)
    workdir = Path(workdir)
    assets = workdir / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    char_dir = os.getenv("CHARACTER_DIR") or None
    clips = []
    try:
        for i, scene in enumerate(script["scenes"]):
            print(f"  scene {i + 1}/{len(script['scenes'])}")
            audio = assets / f"scene{i:02d}.mp3"
            _tts(scene["narration"], audio)
            bg = _stock(scene["visual_query"], fmt, assets / f"scene{i:02d}")
            clips.append(build_scene(scene["narration"], audio, bg, W, H, char_dir))
        final = concatenate_videoclips(clips, method="compose")
        out = workdir / "final.mp4"
        print("  encoding final video (a few minutes; progress bar below)...")
        final.write_videofile(str(out), fps=FPS, codec="libx264", audio_codec="aac", preset="ultrafast", threads=4, logger="bar")
        duration = final.duration
    finally:
        for c in clips:
            c.close()
    thumb = _thumbnail(out, script.get("thumbnail_text", script["title"]), workdir / "thumbnail.jpg")
    return {"video": str(out), "thumbnail": str(thumb), "duration": duration}


def revise_visuals(script: dict, notes: str) -> dict:
    """Use reviewer notes to rewrite the visual_query of scenes (the Editor's way of 're-cutting')."""
    system = "You are a video editor choosing stock-footage search queries."
    prompt = f"""Scenes (JSON):
{script['scenes']}

Reviewer notes about the rendered video:
{notes}

Rewrite 'visual_query' for scenes that the notes say look wrong, irrelevant or repetitive. Keep narration unchanged.
Return JSON: {{"scenes": [ ...same list, same order, same keys... ]}}"""
    new = ask_json(system, prompt, max_tokens=6000, light=True)["scenes"]
    if len(new) == len(script["scenes"]):
        script = {**script, "scenes": new}
    return script
"""Agent 3: Editor. Voiceover (edge-tts) + 1-3 moving stock shots per scene + optional talking character
+ word-by-word captions + background music -> MP4."""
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


async def _edge_save(text: str, voice: str, path: Path):
    """Save the voiceover and return word timings [(start_s, end_s, word)] reported by the voice service."""
    words = []
    comm = edge_tts.Communicate(text, voice, boundary="WordBoundary")
    with open(path, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 1e7  # 100-nanosecond units
                words.append((start, start + chunk["duration"] / 1e7, chunk["text"]))
    return words


def _tts(text: str, path: Path):
    """Voiceover. Returns word timings, or None when they are unknown (offline voices).
    Retries and other voices first; on a Mac, falls back to the built-in 'say' voice."""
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
                words = asyncio.run(_edge_save(text, v, path))
                if path.exists() and path.stat().st_size > 1000:
                    time.sleep(0.3)  # be gentle with the free service
                    return words or None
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


def _pick_unused(items, used, prefix, top=8):
    """Random pick among the top results not already in this video (so shots don't repeat)."""
    if used is None:
        return random.choice(items[:5])
    fresh = [x for x in items if f"{prefix}{x.get('id')}" not in used] or items
    x = random.choice(fresh[:top])
    used.add(f"{prefix}{x.get('id')}")
    return x


def _pexels(query: str, fmt: str, dest_stem: Path, used=None):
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
            params={"query": query, "per_page": 15, "orientation": orientation},
            timeout=30,
        )
        r.raise_for_status()
        vids = r.json().get("videos", [])
        if vids:
            v = _pick_unused(vids, used, "pexels-v")
            files = [f for f in v["video_files"] if f.get("file_type") == "video/mp4" and f.get("width")]
            if files:
                best = min(files, key=lambda f: abs(f["width"] - target_w))
                return _download(best["link"], dest_stem.with_suffix(".mp4"))
        r = requests.get(
            "https://api.pexels.com/v1/search",
            headers=headers,
            params={"query": query, "per_page": 10, "orientation": orientation},
            timeout=30,
        )
        r.raise_for_status()
        photos = r.json().get("photos", [])
        if photos:
            return _download(_pick_unused(photos, used, "pexels-p")["src"]["large2x"], dest_stem.with_suffix(".jpg"))
    except Exception as e:
        print(f"  (pexels '{query}' failed: {e})")
    return None


def _pixabay(query: str, fmt: str, dest_stem: Path, used=None):
    """Free alternative to Pexels: returns a downloaded video (preferred) or photo, or None."""
    key = os.getenv("PIXABAY_API_KEY")
    if not key:
        return None
    try:
        r = requests.get(
            "https://pixabay.com/api/videos/",
            params={"key": key, "q": query[:100], "per_page": 15, "safesearch": "true"},
            timeout=30,
        )
        r.raise_for_status()
        hits = r.json().get("hits", [])
        if hits:
            v = _pick_unused(hits, used, "pixabay-v")["videos"]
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
            return _download(_pick_unused(hits, used, "pixabay-p")["largeImageURL"], dest_stem.with_suffix(".jpg"))
    except Exception as e:
        print(f"  (pixabay '{query}' failed: {e})")
    return None


def _stock(query: str, fmt: str, dest_stem: Path, used=None):
    """Try Pexels, then Pixabay. Returns None (plain background) if neither key works.
    'used' is a set of clip ids already in this video; new picks avoid them and are added to it."""
    return _pexels(query, fmt, dest_stem, used) or _pixabay(query, fmt, dest_stem, used)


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


# ---------- captions: word by word ----------
def _estimate_words(narration: str, dur: float):
    """Word timings when the voice didn't report them: spread by word length, with pauses at punctuation."""
    tokens = narration.split()
    if not tokens:
        return []
    weights = [len(t) + 2 + (4 if t[-1] in ".!?" else 2 if t[-1] in ",;:" else 0) for t in tokens]
    scale = dur * 0.97 / sum(weights)
    out, t = [], 0.0
    for tok, w in zip(tokens, weights):
        out.append((t, t + w * scale, tok))
        t += w * scale
    return out


def _chunks(words, max_words: int = 4, max_chars: int = 22):
    """Group words into short on-screen phrases, breaking at pauses (punctuation) and length."""
    groups, cur = [], []
    for i, w in enumerate(words):
        cur.append(i)
        nxt = words[i + 1] if i + 1 < len(words) else None
        pause = nxt is not None and nxt[0] - w[1] > 0.25
        text_len = sum(len(words[j][2]) + 1 for j in cur)
        if nxt is None or pause or len(cur) >= max_words or text_len >= max_chars or w[2][-1:] in ".!?,;:":
            groups.append(cur)
            cur = []
    return groups


def _phrase_image(words, hi: int, W: int, H: int):
    """RGBA image of a phrase with word number 'hi' highlighted. Cropped to the text so it stays light in memory."""
    size = int(H * 0.09) if W > H else int(W * 0.095)
    font = _font(size)
    stroke = max(3, size // 12)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    space = probe.textlength(" ", font=font)
    max_w = int(W * 0.88)
    lines, cur, cur_w = [], [], 0.0
    for k, w in enumerate(words):
        ww = probe.textlength(w, font=font)
        add = ww if not cur else space + ww
        if cur and cur_w + add > max_w:
            lines.append((cur, cur_w))
            cur, cur_w = [], 0.0
            add = ww
        cur.append((k, w, ww))
        cur_w += add
    lines.append((cur, cur_w))
    lh = int(size * 1.2)
    pad = stroke * 2 + 6
    img_w = int(max(lw for _, lw in lines)) + pad * 2
    img = Image.new("RGBA", (img_w, lh * len(lines) + pad * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for li, (line, lw) in enumerate(lines):
        x = (img_w - lw) / 2
        for k, w, ww in line:
            color = (255, 221, 0, 255) if k == hi else (255, 255, 255, 255)
            d.text((x, pad + li * lh), w, font=font, fill=color, stroke_width=stroke, stroke_fill=(0, 0, 0, 255))
            x += ww + space
    return np.array(img)


def _captions(narration: str, words, dur: float, W: int, H: int, top: bool):
    """One small image per spoken word: the current phrase, with the word being said in yellow."""
    words = [(s, e, w) for s, e, w in (words or []) if w.strip()] or _estimate_words(narration, dur)
    layers = []
    for group in _chunks(words):
        texts = [words[j][2] for j in group]
        for pos, j in enumerate(group):
            start = words[j][0]
            end = words[j + 1][0] if j + 1 < len(words) else dur  # stay on screen until the next word starts
            if end - start <= 0.01 or start >= dur:
                continue
            arr = _phrase_image(texts, pos, W, H)
            h, w = arr.shape[:2]
            y = int(H * 0.08) if top else (int(H * 0.80) - h // 2 if W > H else int(H * 0.68) - h // 2)
            layers.append(ImageClip(arr).with_start(start).with_duration(min(end, dur) - start).with_position(((W - w) // 2, y)))
    return layers


# ---------- visuals: several shots per scene, each slowly zooming/panning ----------
SHOT_SECONDS = 3.5  # a new shot about every 3.5 seconds
MAX_SHOTS = 3
_open_clips = []  # video readers to close after rendering


def _plain(W: int, H: int, dur: float):
    return ColorClip((W, H), color=(20, 24, 38), duration=dur)


def _moving(c, W: int, H: int, dur: float):
    """Fill the frame and add a slow zoom in or out with a gentle pan (a 'Ken Burns' move)."""
    s = max(W / c.w, H / c.h)
    z0, z1 = random.choice([(1.0, 1.12), (1.12, 1.0)])
    dx, dy = random.uniform(-1, 1), random.uniform(-0.6, 0.6)

    def frame(get_frame, t):
        f = get_frame(t)
        p = min(max(t / dur, 0.0), 1.0) if dur > 0 else 0.0
        z = z0 + (z1 - z0) * p
        fh, fw = f.shape[:2]
        cw, ch = min(W / (s * z), fw), min(H / (s * z), fh)
        cx = fw / 2 + dx * (fw - cw) / 2 * (p - 0.5)
        cy = fh / 2 + dy * (fh - ch) / 2 * (p - 0.5)
        box = (cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2)
        return np.asarray(Image.fromarray(f).resize((W, H), Image.BILINEAR, box=box))

    out = c.transform(frame, apply_to=[])
    out.size = (W, H)
    return out.with_duration(dur)


def _shot(path, dur: float, W: int, H: int):
    if not path:
        return _plain(W, H, dur)
    try:
        if Path(path).suffix.lower() in (".mp4", ".mov", ".webm"):
            c = VideoFileClip(str(path)).without_audio()
            _open_clips.append(c)
            start = random.uniform(0, max(0.0, c.duration - dur)) if c.duration > dur else 0
            c = c.with_effects([vfx.Loop(duration=dur)]) if c.duration < dur else c.subclipped(start, start + dur)
        else:
            c = ImageClip(str(path)).with_duration(dur)
        return _moving(c, W, H, dur)
    except Exception as e:
        print(f"  (could not read {Path(path).name}: {str(e)[:80]}; using a plain background)")
        return _plain(W, H, dur)


def _background(paths, dur: float, W: int, H: int):
    """Split the scene into equal shots, one per downloaded clip."""
    paths = list(paths) or [None]
    n = len(paths)
    return concatenate_videoclips([_shot(p, dur / n, W, H) for p in paths]).with_duration(dur)


def _scene_shots(scene: dict, dur: float, fmt: str, assets: Path, i: int, used: set):
    """Download 1-3 different clips for a scene (more shots for longer scenes).
    The first keeps the name sceneNN.* (the thumbnailer reads it)."""
    n = max(1, min(MAX_SHOTS, round(dur / SHOT_SECONDS)))
    queries = [scene["visual_query"]] + [q for q in scene.get("more_queries", []) if isinstance(q, str) and q.strip()]
    paths = []
    for k in range(n):
        stem = assets / (f"scene{i:02d}" if k == 0 else f"scene{i:02d}_{k}")
        p = _stock(queries[k % len(queries)], fmt, stem, used)
        if p:
            paths.append(p)
    return paths


# ---------- background music ----------
def _synth_music(dur: float, fps: int = 22050):
    """A soft, royalty-free ambient pad (generated here, so no licence questions)."""
    from moviepy.audio.AudioClip import AudioArrayClip

    progression = [(220.0, 261.63, 329.63), (174.61, 220.0, 261.63), (261.63, 329.63, 392.0), (196.0, 246.94, 293.66)]
    chord_s = 4.0
    n = int(dur * fps) + fps
    t = np.arange(n, dtype=np.float32) / fps
    out = np.zeros(n, dtype=np.float32)
    seg = int(chord_s * fps)
    fade = int(1.0 * fps)
    for c in range(int(np.ceil(n / seg))):
        a, b = max(0, c * seg - fade), min(n, (c + 1) * seg + fade)
        if a >= b:
            continue
        tt = t[a:b]
        env = np.sin(np.pi * np.arange(b - a, dtype=np.float32) / (b - a)) ** 2
        for f in progression[c % len(progression)]:
            out[a:b] += env * (np.sin(2 * np.pi * f * tt) + 0.5 * np.sin(2 * np.pi * f * 1.003 * tt) + 0.15 * np.sin(4 * np.pi * f * tt))
    out /= np.abs(out).max() or 1
    return AudioArrayClip(np.stack([out, out], axis=1), fps=fps).with_duration(dur)


def _music(dur: float):
    """Background music: a random track from MUSIC_DIR (default: music/), else a generated pad.
    MUSIC_VOLUME sets the level (default 0.10); MUSIC=off turns it off."""
    from moviepy.audio.fx import AudioFadeIn, AudioFadeOut, AudioLoop, MultiplyVolume

    if os.getenv("MUSIC", "on").strip().lower() in ("off", "0", "false", "no"):
        return None
    vol = float(os.getenv("MUSIC_VOLUME", "0.10"))
    folder = Path(os.getenv("MUSIC_DIR", "music"))
    tracks = sorted(p for p in folder.glob("*") if p.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg")) if folder.is_dir() else []
    try:
        if tracks:
            track = random.choice(tracks)
            print(f"  (music: {track.name})")
            m = AudioFileClip(str(track))
            m = m.with_effects([AudioLoop(duration=dur)]) if m.duration < dur else m.subclipped(0, dur)
        else:
            print("  (music: generated ambient pad; put your own tracks in music/ to use them)")
            m = _synth_music(dur)
            vol *= 0.35  # the pad is steady, so it sounds louder than a mixed track at the same peak
        return m.with_effects([MultiplyVolume(vol), AudioFadeIn(1.5), AudioFadeOut(2.5)])
    except Exception as e:
        print(f"  (music skipped: {e})")
        return None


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


def build_scene(narration: str, audio_path: Path, bg_paths, W: int, H: int, char_dir=None, words=None):
    audio = AudioFileClip(str(audio_path))
    dur = audio.duration
    layers = [_background(bg_paths, dur, W, H)]
    char = _character_layers(audio_path, dur, W, H, char_dir) if char_dir else []
    layers += char
    layers += _captions(narration, words, dur, W, H, top=bool(char))
    return CompositeVideoClip(layers, size=(W, H)).with_duration(dur).with_audio(audio)


def _thumbnail(video_path: Path, text: str, out: Path, at: float = 1.0):
    clip = VideoFileClip(str(video_path))
    frame = clip.get_frame(min(at, clip.duration / 2))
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


# ---------- your face: intro and outro ----------
FACE_EXTS = (".mp4", ".mov", ".m4v")


def _face_path(kind: str, fmt: str):
    """face/intro.* and face/outro.* for long videos; Shorts only use face/intro_short.* / face/outro_short.*.
    INTRO_VIDEO / OUTRO_VIDEO (long) and FACE_DIR override the defaults."""
    folder = Path(os.getenv("FACE_DIR", "face"))
    if fmt == "short":
        names = [f"{kind}_short"]
    else:
        env = os.getenv(f"{kind.upper()}_VIDEO")
        if env:
            return Path(env) if Path(env).exists() else None
        names = [kind]
    for n in names:
        for ext in FACE_EXTS:
            if (folder / f"{n}{ext}").exists():
                return folder / f"{n}{ext}"
    return None


def _blurred(c, W: int, H: int):
    """The clip filling the frame, blurred and darkened: a backdrop for a clip of another shape."""
    from PIL import ImageFilter

    s = max(W / c.w, H / c.h)

    def frame(get_frame, t):
        im = Image.fromarray(get_frame(t))
        cw, ch = W / s, H / s
        box = ((im.width - cw) / 2, (im.height - ch) / 2, (im.width + cw) / 2, (im.height + ch) / 2)
        small = im.resize((max(1, W // 8), max(1, H // 8)), Image.BILINEAR, box=box).filter(ImageFilter.GaussianBlur(4))
        return (np.asarray(small.resize((W, H), Image.BILINEAR)) * 0.45).astype("uint8")

    out = c.transform(frame, apply_to=[])
    out.size = (W, H)
    return out


def _face(kind: str, fmt: str, W: int, H: int):
    """Your recorded intro/outro, fitted to the video frame with its sound leveled to match the narration."""
    path = _face_path(kind, fmt)
    if not path:
        return None
    try:
        c = VideoFileClip(str(path))
        _open_clips.append(c)
        if c.duration > 12:
            print(f"  (note: your {kind} is {c.duration:.0f}s; 5-8 seconds keeps viewers watching)")
        if abs(c.w / c.h - W / H) < 0.05:  # same shape: fill the frame
            s = max(W / c.w, H / c.h)
            v = c.resized((math.ceil(c.w * s), math.ceil(c.h * s))).cropped(width=W, height=H, x_center=c.w * s / 2, y_center=c.h * s / 2)
        else:  # e.g. a vertical phone clip in a horizontal video: centered over a blurred copy of itself
            s = min(W / c.w, H / c.h)
            fg = c.resized((math.ceil(c.w * s), math.ceil(c.h * s))).with_position("center")
            v = CompositeVideoClip([_blurred(c.without_audio(), W, H), fg.without_audio()], size=(W, H)).with_duration(c.duration)
        if c.audio is not None:
            from moviepy.audio.fx import AudioFadeIn, AudioFadeOut, MultiplyVolume

            peak = c.audio.max_volume()
            peak = float(peak.max() if hasattr(peak, "max") else peak)
            gain = min(4.0, 0.55 / peak) if peak > 0.01 else 1.0
            v = v.with_audio(c.audio.with_effects([MultiplyVolume(gain), AudioFadeIn(0.05), AudioFadeOut(0.15)]))
        print(f"  (your {kind}: {path.name}, {c.duration:.1f}s)")
        return v.with_duration(c.duration)
    except Exception as e:
        print(f"  ({kind} skipped, could not read {path.name}: {str(e)[:100]})")
        return None


# ---------- public API ----------
def make_video(script: dict, workdir: Path, fmt: str = "long"):
    """Render the script to workdir/final.mp4 and workdir/thumbnail.jpg."""
    from moviepy import CompositeAudioClip

    W, H = _size(fmt)
    workdir = Path(workdir)
    assets = workdir / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    char_dir = os.getenv("CHARACTER_DIR") or None
    clips, used = [], set()
    intro_s = 0.0
    _open_clips.clear()
    try:
        for i, scene in enumerate(script["scenes"]):
            print(f"  scene {i + 1}/{len(script['scenes'])}")
            audio = assets / f"scene{i:02d}.mp3"
            words = _tts(scene["narration"], audio)
            a = AudioFileClip(str(audio))
            dur = a.duration
            a.close()
            shots = _scene_shots(scene, dur, fmt, assets, i, used)
            clips.append(build_scene(scene["narration"], audio, shots, W, H, char_dir, words))
        final = concatenate_videoclips(clips, method="compose")
        music = _music(final.duration)  # music under the narrated part only, not over your own voice
        if music is not None:
            final = final.with_audio(CompositeAudioClip([final.audio, music]).with_duration(final.duration))
        intro, outro = _face("intro", fmt, W, H), _face("outro", fmt, W, H)
        intro_s = intro.duration if intro is not None else 0.0
        if intro is not None or outro is not None:
            final = concatenate_videoclips([x for x in (intro, final, outro) if x is not None], method="compose")
        out = workdir / "final.mp4"
        print("  encoding final video (a few minutes; progress bar below)...")
        final.write_videofile(str(out), fps=FPS, codec="libx264", audio_codec="aac", preset="ultrafast", threads=4, logger="bar",
                             temp_audiofile=str(workdir / "temp_audio.m4a"))  # per-run temp file: parallel runs can't clash
        duration = final.duration
    finally:
        for c in clips + _open_clips:
            try:
                c.close()
            except Exception:
                pass
        _open_clips.clear()
    thumb = _thumbnail(out, script.get("thumbnail_text", script["title"]), workdir / "thumbnail.jpg", at=intro_s + 1.0)
    return {"video": str(out), "thumbnail": str(thumb), "duration": duration}


def revise_visuals(script: dict, notes: str) -> dict:
    """Use reviewer notes to rewrite the visual_query of scenes (the Editor's way of 're-cutting')."""
    system = "You are a video editor choosing stock-footage search queries."
    prompt = f"""Scenes (JSON):
{script['scenes']}

Reviewer notes about the rendered video:
{notes}

Rewrite 'visual_query' (and 'more_queries', if present) for scenes that the notes say look wrong, irrelevant or
repetitive. Keep narration unchanged.
Return JSON: {{"scenes": [ ...same list, same order, same keys... ]}}"""
    new = ask_json(system, prompt, max_tokens=6000, light=True)["scenes"]
    if len(new) == len(script["scenes"]):
        script = {**script, "scenes": new}
    return script
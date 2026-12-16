"""Agent 7: Thumbnailer. Looks at the real video scenes, designs 3 thumbnails, keeps the best at phone size."""
import os
from pathlib import Path

from moviepy import VideoFileClip
from PIL import Image, ImageDraw, ImageEnhance

import editor
from llm import ask_json

W, H = 1280, 720
PALETTES = {
    "yellow": (255, 221, 0),
    "cyan": (0, 224, 255),
    "orange": (255, 140, 0),
    "green": (80, 255, 120),
    "pink": (255, 90, 170),
}


def _font(size: int):
    for p in (
        "/System/Library/Fonts/Supplemental/Impact.ttf",
        "/Library/Fonts/Impact.ttf",
        "C:/Windows/Fonts/impact.ttf",
    ):
        if os.path.exists(p):
            from PIL import ImageFont

            return ImageFont.truetype(p, size)
    return editor._font(size)


# ---------- look at the real video ----------
def _grab(path: Path) -> Image.Image:
    if path.suffix.lower() == ".mp4":
        clip = VideoFileClip(str(path))
        try:
            return Image.fromarray(clip.get_frame(clip.duration * 0.4)).convert("RGB")
        finally:
            clip.close()
    return Image.open(path).convert("RGB")


def scene_frames(workdir, script: dict, max_n: int = 8):
    """Frames from the stock footage of the video's scenes (no captions on them).
    Returns a list of (scene_number, image) spread across the video."""
    assets = Path(workdir) / "assets"
    n = len(script["scenes"])
    idxs = list(range(n)) if n <= max_n else sorted({round(i * (n - 1) / (max_n - 1)) for i in range(max_n)})
    out = []
    for i in idxs:
        for ext in (".mp4", ".jpg"):
            p = assets / f"scene{i:02d}{ext}"
            if p.exists():
                try:
                    out.append((i, _grab(p)))
                except Exception as e:
                    print(f"  (could not read frame from {p.name}: {e})")
                break
    return out


def _frame_sheet(frames, path: Path) -> Path:
    """One numbered contact sheet of the frames, so the model can see them and refer to them by number."""
    cols = 4
    tw, th = 400, 225
    rows = (len(frames) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * th), (20, 20, 20))
    d = ImageDraw.Draw(sheet)
    for k, (_, im) in enumerate(frames):
        x, y = (k % cols) * tw, (k // cols) * th
        sheet.paste(im.resize((tw, th)), (x, y))
        d.rectangle([x, y, x + 60, y + 52], fill=(0, 0, 0))
        d.text((x + 8, y + 4), str(k), font=_font(44), fill=(255, 221, 0))
    sheet.save(path, quality=85)
    return path


# ---------- the designer: decides the concepts ----------
def concepts(script: dict, frames, workdir: Path, n: int = 3):
    system = "You design high-click-through YouTube thumbnails for an honest educational channel."
    narration = "\n".join(f"- scene {i + 1}: {s['narration'][:140]}" for i, s in enumerate(script["scenes"]))
    base = f"""Video title: {script['title']}
Description: {script['description'][:300]}
What the video says, scene by scene:
{narration[:2500]}
"""
    rules = f"""
Design {n} DIFFERENT thumbnail concepts, each a different angle (curiosity, clear benefit, contrast or before/after).
Rules: the text is 2 to 4 words that ADD to the title instead of repeating it; the promise must be true for what the
video actually shows and says; 'highlight' is the one word from the text to color."""
    images = None
    if frames:
        sheet = _frame_sheet(frames, Path(workdir) / "thumbnail_frames.jpg")
        images = [str(sheet)]
        lines = "\n".join(f"  frame {k} = scene {i + 1}" for k, (i, _) in enumerate(frames))
        base += f"\nThe attached image shows real frames from the video, numbered:\n{lines}\n"
        rules += """
'frame' is the number of the frame to use as the background: pick a clear, uncluttered one that fits the text,
and use a different frame for each concept where possible. 'image_query' (2-4 concrete words) is a backup stock-photo search."""
        shape = '{"variants": [{"text": str, "highlight": str, "palette": "yellow|cyan|orange|green|pink", "layout": "left|right", "frame": int, "image_query": str}]}'
    else:
        rules += "\n'image_query' is 2-4 concrete, photographable words for the background photo (no text, no logos, no named people)."
        shape = '{"variants": [{"text": str, "highlight": str, "palette": "yellow|cyan|orange|green|pink", "layout": "left|right", "image_query": str}]}'
    return ask_json(system, base + rules + f"\nReturn JSON: {shape}", images=images)["variants"][:n]


# ---------- the artist: draws them ----------
def _cover(im: Image.Image) -> Image.Image:
    s = max(W / im.width, H / im.height)
    im = im.resize((int(im.width * s) + 1, int(im.height * s) + 1))
    left, top = (im.width - W) // 2, (im.height - H) // 2
    return im.crop((left, top, left + W, top + H))


def _background(v: dict, frames, video_path: str, idx: int, assets: Path) -> Image.Image:
    """A real scene frame of the video first (the chosen one, else another), then a stock photo, then plain dark.
    Frames of the finished video are never used: they have captions burned in."""
    if frames:
        k = v.get("frame")
        return frames[k if isinstance(k, int) and 0 <= k < len(frames) else idx % len(frames)][1]
    query = v.get("image_query") or "abstract technology"
    path = editor._stock(query, "long", assets / f"thumb_bg{idx}")
    try:
        if path:
            return _grab(Path(path))
    except Exception as e:
        print(f"  (thumbnail background '{query}' failed: {e})")
    return Image.new("RGB", (W, H), (18, 22, 38))


def _layout(words, d):
    """Largest font size at which the words fit in at most 3 lines on the text side."""
    max_w, max_h = int(W * 0.55), int(H * 0.72)
    size = 60
    for size in range(190, 60, -8):
        font = _font(size)
        space = d.textlength(" ", font=font)
        lines, cur, cur_w = [], [], 0.0
        for w in words:
            ww = d.textlength(w, font=font)
            add = ww if not cur else space + ww
            if cur and cur_w + add > max_w:
                lines.append(cur)
                cur, cur_w = [w], ww
            else:
                cur.append(w)
                cur_w += add
        lines.append(cur)
        line_h = int(size * 1.05)
        widest = max(sum(d.textlength(w, font=font) for w in ln) + space * (len(ln) - 1) for ln in lines)
        if widest <= max_w and line_h * len(lines) <= max_h and len(lines) <= 3:
            break
    return font, size, lines, line_h, space


def _compose(bg: Image.Image, v: dict, path: Path):
    im = _cover(bg)
    im = ImageEnhance.Contrast(im).enhance(1.15)
    im = ImageEnhance.Color(im).enhance(1.25)
    left = v.get("layout", "left") != "right"

    # dark gradient on the text side so the words stay readable on any picture
    grad = Image.new("L", (W, H), 0)
    gd = ImageDraw.Draw(grad)
    for x in range(W):
        t = 1 - (x if left else W - 1 - x) / (W * 0.75)
        gd.line([(x, 0), (x, H)], fill=int(max(0.0, t) * 215))
    im = Image.composite(Image.new("RGB", (W, H), (0, 0, 0)), im, grad)

    d = ImageDraw.Draw(im)
    accent = PALETTES.get(v.get("palette"), PALETTES["yellow"])
    words = str(v["text"]).upper().split()
    strip = ".,!?:;'\""
    hl = str(v.get("highlight", "")).upper().strip(strip)
    font, size, lines, line_h, space = _layout(words, d)
    block_h = line_h * len(lines)
    y = (H - block_h) // 2 - 12
    x0 = int(W * 0.05) if left else int(W * 0.40)
    for line in lines:
        x = x0
        for w in line:
            col = accent if w.strip(strip) == hl else (255, 255, 255)
            d.text((x, y), w, font=font, fill=col, stroke_width=max(4, size // 16), stroke_fill=(0, 0, 0))
            x += d.textlength(w, font=font) + space
        y += line_h
    d.rectangle([x0, y + 6, x0 + int(W * 0.12), y + 18], fill=accent)

    logo = os.getenv("CHANNEL_LOGO")
    if logo and os.path.exists(logo):
        lg = Image.open(logo).convert("RGBA")
        lg.thumbnail((120, 120))
        im.paste(lg, ((W - 140) if left else 20, H - 140), lg)

    for q in (92, 85, 78, 70):  # YouTube's limit is 2 MB
        im.save(path, quality=q)
        if path.stat().st_size < 1_900_000:
            break
    return im


# ---------- the art director: picks the best at phone size ----------
def _pick(script: dict, paths) -> int:
    tw, th = 420, 236  # roughly how big a thumbnail looks on a phone
    sheet = Image.new("RGB", (len(paths) * tw + (len(paths) - 1) * 12, th), (30, 30, 30))
    for i, p in enumerate(paths):
        sheet.paste(Image.open(p).resize((tw, th)), (i * (tw + 12), 0))
    sheet_path = Path(paths[0]).with_name("thumbnail_compare.jpg")
    sheet.save(sheet_path, quality=88)
    try:
        r = ask_json(
            "You are a YouTube thumbnail expert.",
            f"""These are {len(paths)} thumbnail options (A, B, C from left to right) at phone size for the video "{script['title']}".
Pick the one that is most readable at this size, has the strongest contrast, and makes people curious
without misleading them. Return JSON: {{"best": 0, 1 or 2 (position, starting at 0), "reason": str}}""",
            images=[str(sheet_path)],
            light=True,
        )
        best = int(r.get("best", 0))
        if not 0 <= best < len(paths):
            best = 0
        print(f"  (picked {'ABC'[best]}: {r.get('reason', '')})")
        return best
    except Exception as e:
        print(f"  (could not compare thumbnails: {e}; using A)")
        return 0


def make(script: dict, workdir, video_path: str, n: int = 3) -> Path:
    """Create thumbnail_A/B/C.jpg from the video's own scenes; copy the best to thumbnail.jpg."""
    workdir = Path(workdir)
    assets = workdir / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    frames = scene_frames(workdir, script)
    paths = []
    for i, v in enumerate(concepts(script, frames, workdir, n)):
        p = workdir / f"thumbnail_{'ABC'[i]}.jpg"
        _compose(_background(v, frames, video_path, i, assets), v, p)
        paths.append(p)
    final = workdir / "thumbnail.jpg"
    final.write_bytes(paths[_pick(script, paths)].read_bytes())
    return final
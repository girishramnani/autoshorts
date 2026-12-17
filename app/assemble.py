"""ffmpeg/Pillow helpers: stitch AI clips into a Short, or animate Claude's SVG scenes into one."""
import json
import os
import random
import re
import subprocess
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FPS = 30
SIZES = {"short": (1080, 1920), "long": (1920, 1080)}
W, H = SIZES["short"]
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]
MUSIC_DIR = Path(os.getenv("MUSIC_DIR", Path(__file__).resolve().parent.parent / "assets" / "music"))


def _ff(*args: str) -> None:
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-800:]}")


def _has_audio(p: Path) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
                        "stream=index", "-of", "json", str(p)], capture_output=True, text=True)
    return bool(json.loads(r.stdout or "{}").get("streams"))


def _font(size: int):
    for f in FONT_CANDIDATES:
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default(size=size)


def caption_png(text: str, out: Path, y_center: int = 1520, size: int = 76,
                frame: tuple[int, int] = (1080, 1920), wrap: int = 22, box: bool = False) -> Path:
    """Transparent full-frame PNG with a bold outlined caption (optionally on a dark box)."""
    fw, fh = frame
    text = re.sub(r"[^\u0000-\uFFFF]", "", text).strip()  # drop emoji the font can't draw
    img = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    font = _font(size)
    lines = textwrap.wrap(text, width=wrap) or [""]
    line_h = int(size * 1.2)
    y = y_center - line_h * len(lines) // 2
    if box and text:
        tw = max(d.textlength(l, font=font) for l in lines)
        d.rounded_rectangle(((fw - tw) / 2 - 36, y - 22, (fw + tw) / 2 + 36, y + line_h * len(lines) + 14),
                            radius=18, fill=(0, 0, 0, 150))
    for line in lines:
        tw = d.textlength(line, font=font)
        d.text(((fw - tw) / 2, y), line, font=font, fill="white", stroke_width=max(3, size // 10),
               stroke_fill="black")
        y += line_h
    img.save(out)
    return out


def _layout(fmt: str) -> dict:
    """Where captions go for each format."""
    if fmt == "long":
        return {"frame": SIZES["long"], "hook": dict(y_center=150, size=64, wrap=40),
                "chapter": dict(y_center=110, size=54, wrap=40, box=True),
                "scene": dict(y_center=960, size=56, wrap=44)}
    return {"frame": SIZES["short"], "hook": dict(y_center=330, size=76, wrap=22),
            "chapter": dict(y_center=330, size=64, wrap=22, box=True),
            "scene": dict(y_center=1520, size=76, wrap=22)}


def duration(p: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                        "default=nw=1:nk=1", str(p)], capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


def chapter_starts(seg_durations: list[float], seg_chapters: list[int]) -> list[float]:
    """Start time of each chapter, given segment durations and each segment's chapter index."""
    starts, t = {}, 0.0
    for d, c in zip(seg_durations, seg_chapters):
        starts.setdefault(c, t)
        t += d
    return [starts[c] for c in sorted(starts)]


def youtube_chapters(titles: list[str], starts: list[float], total: float) -> str:
    """'0:00 Intro' lines. YouTube needs >=3 chapters, first at 0:00, each >=10 s; else ''."""
    if len(titles) < 3 or not starts or starts[0] != 0:
        return ""
    ends = starts[1:] + [total]
    if any(e - s < 10 for s, e in zip(starts, ends)):
        return ""
    fmt = lambda t: f"{int(t) // 3600}:{int(t) % 3600 // 60:02d}:{int(t) % 60:02d}" if total >= 3600 \
        else f"{int(t) // 60}:{int(t) % 60:02d}"
    return "\n".join(f"{fmt(s)} {t}" for s, t in zip(starts, titles))


def _music() -> Path | None:
    tracks = [p for p in MUSIC_DIR.glob("*") if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg")]
    return random.choice(tracks) if tracks else None


def _finish(video_only_or_with_audio: Path, out: Path, keep_audio: bool) -> Path:
    """Add music (if assets/music has tracks) or silence, encode final mp4."""
    music = _music()
    src = ["-i", str(video_only_or_with_audio)]
    if keep_audio and music:
        _ff(*src, "-stream_loop", "-1", "-i", str(music), "-filter_complex",
            "[1:a]volume=0.25[m];[0:a][m]amix=inputs=2:duration=first[a]",
            "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-shortest", str(out))
    elif keep_audio:
        _ff(*src, "-c", "copy", str(out))
    elif music:
        _ff(*src, "-stream_loop", "-1", "-i", str(music), "-map", "0:v", "-map", "1:a",
            "-af", "volume=0.6", "-c:v", "copy", "-c:a", "aac", "-shortest", str(out))
    else:
        _ff(*src, "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-map", "0:v", "-map", "1:a",
            "-c:v", "copy", "-c:a", "aac", "-shortest", str(out))
    return out


# ---------------------------------------------------------------- Higgsfield path
def _overlay_titles(src: Path, hook: str, titles: list[str], starts: list[float], fmt: str,
                    workdir: Path, out: Path, has_audio: bool) -> None:
    """Burn the hook (first 3 s) and each chapter title (3.5 s from its start) onto `src`.
    Both sit at the top of the frame, so a chapter starting during the hook waits for it to end."""
    lay = _layout(fmt)
    pngs = [caption_png(hook, workdir / "hook.png", frame=lay["frame"], **lay["hook"])]
    windows = ["lte(t,3)"]
    for i, (t, st) in enumerate(zip(titles, starts)):
        pngs.append(caption_png(t, workdir / f"chapter_{i}.png", frame=lay["frame"], **lay["chapter"]))
        st = max(st + 0.3, 3.2 if hook else 0.3)
        windows.append(f"between(t,{st:.2f},{st + 3.5:.2f})")
    inputs, chain, prev = [], [], "0:v"
    for i, (p, w) in enumerate(zip(pngs, windows)):
        inputs += ["-i", str(p)]
        tag = f"v{i}"
        chain.append(f"[{prev}][{i + 1}:v]overlay=0:0:enable='{w}'[{tag}]")
        prev = tag
    _ff("-i", str(src), *inputs, "-filter_complex", ";".join(chain), "-map", f"[{prev}]",
        *(["-map", "0:a", "-c:a", "copy"] if has_audio else []),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", str(out))


def stitch_clips(clips: list[Path], hook: str, workdir: Path, out: Path, fmt: str = "short",
                 chapter_of: list[int] | None = None, chapter_titles: list[str] | None = None) -> dict:
    """Normalise clips to the format's frame @30fps, concat, burn the hook + chapter titles.

    Returns {"duration": seconds, "chapter_starts": [seconds per chapter]}."""
    fw, fh = SIZES[fmt]
    all_audio = all(_has_audio(c) for c in clips)
    norm, durs = [], []
    for i, c in enumerate(clips):
        n = workdir / f"norm_{i}.mp4"
        vf = (f"scale={fw}:{fh}:force_original_aspect_ratio=decrease,"
              f"pad={fw}:{fh}:(ow-iw)/2:(oh-ih)/2,fps={FPS},format=yuv420p")
        audio = ["-c:a", "aac", "-ar", "44100", "-ac", "2"] if all_audio else ["-an"]
        _ff("-i", str(c), "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", *audio, str(n))
        norm.append(n)
        durs.append(duration(n))
    lst = workdir / "list.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in norm))
    concat = workdir / "concat.mp4"
    _ff("-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(concat))
    titles = chapter_titles if fmt == "long" else []
    starts = chapter_starts(durs, chapter_of) if titles and chapter_of else []
    joined = workdir / "joined.mp4"
    _overlay_titles(concat, hook, titles if starts else [], starts, fmt, workdir, joined, all_audio)
    _finish(joined, out, keep_audio=all_audio)
    return {"duration": sum(durs), "chapter_starts": starts}


# ---------------------------------------------------------------- Claude-only fallback path
def _motion(kind: str, frames: int) -> str:
    centre = "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    return {
        "zoom_in": f"z='1+0.12*on/{frames}':{centre}",
        "zoom_out": f"z='1.12-0.12*on/{frames}':{centre}",
        "pan_right": f"z='1.12':x='(iw-iw/zoom)*on/{frames}':y='ih/2-(ih/zoom/2)'",
        "pan_left": f"z='1.12':x='(iw-iw/zoom)*(1-on/{frames})':y='ih/2-(ih/zoom/2)'",
    }.get(kind, f"z='1+0.12*on/{frames}':{centre}")


def animate_scenes(scenes: list[dict], workdir: Path, out: Path, fmt: str = "short",
                   chapter_titles: list[str] | None = None, hook: str = "") -> dict:
    """Render each SVG once, animate it with a Ken-Burns move + caption + fades, then concat.

    Long-form: scenes carry `chapter`; chapter titles and the hook are burned in on top.
    Returns {"duration": seconds, "chapter_starts": [...]}."""
    import cairosvg

    fw, fh = SIZES[fmt]
    lay = _layout(fmt)
    max_secs = 8.0 if fmt == "long" else 6.0
    segs, durs = [], []
    for i, s in enumerate(scenes):
        png = workdir / f"scene_{i}.png"
        cairosvg.svg2png(bytestring=s["svg"].encode(), write_to=str(png),
                         output_width=int(fw * 1.5), output_height=int(fh * 1.5))  # headroom for zoom
        cap = caption_png(s.get("caption", ""), workdir / f"cap_{i}.png", frame=lay["frame"], **lay["scene"])
        secs = float(min(max(s.get("seconds", 3.5), 2.0), max_secs))
        frames = int(secs * FPS)
        durs.append(frames / FPS)
        seg = workdir / f"seg_{i}.mp4"
        _ff("-loop", "1", "-i", str(png), "-i", str(cap), "-filter_complex",
            f"[0:v]zoompan={_motion(s.get('motion', 'zoom_in'), frames)}:d={frames}:s={fw}x{fh}:fps={FPS}[bg];"
            f"[bg][1:v]overlay=0:0,fade=t=in:st=0:d=0.25,fade=t=out:st={secs - 0.25}:d=0.25,"
            f"format=yuv420p[v]",
            "-map", "[v]", "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "20", str(seg))
        segs.append(seg)
    lst = workdir / "list.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in segs))
    joined = workdir / "joined.mp4"
    _ff("-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined))
    starts = []
    if fmt == "long" and chapter_titles:
        starts = chapter_starts(durs, [s.get("chapter", 0) for s in scenes])
        titled = workdir / "titled.mp4"
        _overlay_titles(joined, hook, chapter_titles[:len(starts)], starts, fmt, workdir, titled, False)
        joined = titled
    _finish(joined, out, keep_audio=False)
    return {"duration": sum(durs), "chapter_starts": starts}

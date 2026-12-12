"""Gathers what the preview popup shows. Read-only and silent: videos are never played -
only still frames are taken (no audio is decoded)."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

from . import vision
from .organizer import EXT_TO_CAT
from .utils import human_size

COMIC_EXT = {".cbz", ".cbr", ".cb7", ".cbt"}
VIDEO_EXT = {e for e, c in EXT_TO_CAT.items() if c == "Videos"}
IMAGE_EXT = {e for e, c in EXT_TO_CAT.items() if c == "Images"} | vision.IMAGE_EXT


@dataclass
class Preview:
    path: str
    kind: str = "file"            # image | video | comic | text | folder | file | missing
    info: str = ""
    frames: list = field(default_factory=list)   # PIL images (first one is shown big)
    labels: list = field(default_factory=list)   # caption per frame
    text: str = ""


def load(path: str, max_side: int = 1100) -> Preview:
    p = Preview(path)
    if not os.path.exists(path):
        p.kind, p.info = "missing", "This item no longer exists (moved or deleted)."
        return p
    try:
        st = os.stat(path)
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))
    except OSError:
        st, when = None, ""
    if os.path.isdir(path):
        return _folder(p, when)
    size = human_size(st.st_size) if st else ""
    ext = os.path.splitext(path)[1].lower()
    if not (ext in EXT_TO_CAT or ext in COMIC_EXT):
        ext = vision.sniff_extension(path) or ext
    try:
        if ext in COMIC_EXT or (ext == ".zip" and vision.comic_page_count(path) >= 3):
            pages = vision.comic_pages(path, 8, max_side)
            n = vision.comic_page_count(path)
            p.kind, p.frames = "comic", [_big(x, max_side) for x in pages]
            p.labels = ["Cover"] + [f"Page sample {i}" for i in range(1, len(pages))]
            p.info = f"Comic • {n} pages • {size} • modified {when}"
        elif ext in IMAGE_EXT:
            img, info = vision.open_image(path, max_side)
            p.kind, p.frames, p.labels = "image", [img], ["Image"]
            if info.animated:
                p.frames += [_big(f, max_side) for f in vision.gif_frames(path)[1:]]
                p.labels += [f"Frame {i}" for i in range(1, len(p.frames))]
            p.info = " • ".join(x for x in (
                f"{info.width} x {info.height}", info.fmt, size,
                f"animated, {info.frames} frames (paused)" if info.animated else "",
                f"camera {info.camera}" if info.camera else "", f"taken {info.taken}" if info.taken else "",
                f"modified {when}") if x)
        elif ext in VIDEO_EXT:
            v = vision.probe_video(path, samples=8, max_side=max_side)
            frames = v.frames or []
            p.kind = "video"
            p.frames = [_big(f, max_side) for f in frames]
            if v.duration:
                p.labels = [_clock(v.duration * (0.08 + 0.84 * i / max(1, len(frames) - 1))) for i in range(len(frames))]
            else:
                p.labels = [f"Frame {i + 1}" for i in range(len(frames))]
            p.info = " • ".join(x for x in (
                f"{v.width} x {v.height}" if v.width else "", _clock(v.duration) if v.duration else "",
                size, "paused, muted thumbnails", f"modified {when}") if x)
            if not frames:
                p.text = "Couldn't read frames from this video (unsupported codec or damaged file)."
        else:
            p.kind = "text"
            p.text = vision.text_snippet(path, 20000)
            p.info = f"{ext.upper().lstrip('.') or 'File'} • {size} • modified {when}"
            if not p.text:
                p.kind = "file"
                p.text = "No preview for this type of file."
    except Exception as e:
        p.kind, p.text = "file", f"Couldn't preview this file: {e}"
        p.info = p.info or f"{size} • modified {when}"
    return p


def _folder(p: Preview, when: str) -> Preview:
    p.kind = "folder"
    entries, total, media = [], 0, []
    for root, dirs, files in os.walk(p.path):
        for f in files:
            fp = os.path.join(root, f)
            try:
                s = os.path.getsize(fp)
            except OSError:
                continue
            total += s
            if len(entries) < 400:
                entries.append(f"{os.path.relpath(fp, p.path)}    ({human_size(s)})")
            if os.path.splitext(f)[1].lower() in IMAGE_EXT | VIDEO_EXT | COMIC_EXT and len(media) < 60:
                media.append(fp)
        if len(entries) >= 400 and len(media) >= 60:
            break
    for fp in media[:: max(1, len(media) // 8)][:8]:
        e = os.path.splitext(fp)[1].lower()
        try:
            if e in IMAGE_EXT:
                p.frames.append(vision.open_image(fp, 900)[0])
            elif e in VIDEO_EXT:
                p.frames += vision.probe_video(fp, samples=1).frames
            else:
                p.frames += vision.comic_pages(fp, 1)
            p.labels += [os.path.basename(fp)] * (len(p.frames) - len(p.labels))
        except Exception:
            continue
    p.text = "\n".join(entries) or "(empty folder)"
    p.info = f"Folder • {len(entries)}{'+' if len(entries) >= 400 else ''} files • {human_size(total)} • modified {when}"
    return p


def _big(img, max_side):
    img.thumbnail((max_side, max_side))
    return img


def _clock(sec: float) -> str:
    sec = int(sec)
    h, m, s = sec // 3600, sec // 60 % 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

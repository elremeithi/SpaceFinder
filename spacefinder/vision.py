"""Readers that pull evidence out of files for the local AI to look at: image thumbnails,
video frames, comic pages, text snippets and real file types. These only READ files - every
sorting decision is made by the local AI model (see brain.py).
"""
from __future__ import annotations

import io
import os
import zipfile
from dataclasses import dataclass

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".jfif", ".avif",
             ".heic", ".heif"}


# ------------------------------------------------------------------------------------------
# Looking inside files (no AI needed for these)
# ------------------------------------------------------------------------------------------

@dataclass
class ImageInfo:
    width: int = 0
    height: int = 0
    camera: str = ""            # EXIF make/model
    taken: str = ""             # EXIF DateTimeOriginal "YYYY:MM:DD HH:MM:SS"
    animated: bool = False
    frames: int = 1
    fmt: str = ""


def open_image(path_or_bytes, max_side: int = 640):
    """Open an image quickly (JPEG draft mode), honoring EXIF rotation. Returns (PIL.Image, ImageInfo)."""
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 200_000_000
    src = io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, (bytes, bytearray)) else path_or_bytes
    img = Image.open(src)
    info = ImageInfo(width=img.width, height=img.height, fmt=img.format or "",
                     animated=bool(getattr(img, "is_animated", False)),
                     frames=int(getattr(img, "n_frames", 1)))
    try:
        exif = img.getexif()
        make, model = str(exif.get(271, "")).strip("\x00 "), str(exif.get(272, "")).strip("\x00 ")
        info.camera = (make + " " + model).strip() if (make or model) else ""
        sub = exif.get_ifd(0x8769) if hasattr(exif, "get_ifd") else {}
        info.taken = str(sub.get(36867, "") or exif.get(306, "")).strip("\x00 ")
    except Exception:
        pass
    if img.format == "JPEG":
        img.draft("RGB", (max_side, max_side))
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    img.thumbnail((max_side, max_side))
    return img, info


def gif_frames(path: str, count: int = 3) -> list:
    from PIL import Image
    out = []
    with Image.open(path) as im:
        n = getattr(im, "n_frames", 1)
        for i in sorted({0, n // 2, n - 1})[:count]:
            im.seek(i)
            fr = im.convert("RGB")
            fr.thumbnail((448, 448))
            out.append(fr)
    return out


@dataclass
class VideoInfo:
    width: int = 0
    height: int = 0
    duration: float = 0.0       # seconds (0 if unknown)
    frames: list = None         # sampled PIL frames


def probe_video(path: str, samples: int = 6, max_side: int = 448) -> VideoInfo:
    """Reads a few frames spread through the video (OpenCV, bundled FFmpeg - offline)."""
    info = VideoInfo(frames=[])
    try:
        import cv2
        from PIL import Image
    except ImportError:
        return info
    cap = cv2.VideoCapture(path)
    try:
        if not cap.isOpened():
            return info
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        info.width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        info.height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if n > 0 and 0 < fps < 1000:
            info.duration = n / fps
        positions = [int(n * (0.08 + 0.84 * i / max(1, samples - 1))) for i in range(samples)] if n > 10 else []
        for pos in positions:
            cap.set(cv2.CAP_PROP_POS_FRAMES, pos)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            img.thumbnail((max_side, max_side))
            info.frames.append(img)
        if not positions:  # unknown length (some MKVs): read the first frames sparsely
            for i in range(samples * 60):
                ok, frame = cap.read()
                if not ok:
                    break
                if i % 60 == 30:
                    img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    img.thumbnail((max_side, max_side))
                    info.frames.append(img)
    except Exception:
        pass
    finally:
        cap.release()
    return info


def comic_pages(path: str, count: int = 6, max_side: int = 512) -> list:
    """Sample pages from a .cbz/.zip comic (cover + spread through the book)."""
    pages = []
    try:
        with zipfile.ZipFile(path) as z:
            names = sorted(n for n in z.namelist() if os.path.splitext(n.lower())[1] in IMAGE_EXT
                           and not n.startswith("__MACOSX"))
            if not names:
                return []
            idx = sorted({0} | {int(len(names) * (i + 1) / count) for i in range(count - 1)})
            for i in idx:
                if i < len(names):
                    try:
                        img, _ = open_image(z.read(names[i]), max_side)
                        pages.append(img)
                    except Exception:
                        continue
    except (zipfile.BadZipFile, OSError):
        pass
    return pages


def comic_page_count(path: str) -> int:
    try:
        with zipfile.ZipFile(path) as z:
            return sum(1 for n in z.namelist() if os.path.splitext(n.lower())[1] in IMAGE_EXT)
    except (zipfile.BadZipFile, OSError):
        return 0


# ------------------------------------------------------------------------------------------
# Identify files with no / unknown extension from their contents
# ------------------------------------------------------------------------------------------

MAGIC = [
    (0, b"\xff\xd8\xff", ".jpg"), (0, b"\x89PNG\r\n\x1a\n", ".png"), (0, b"GIF8", ".gif"),
    (8, b"WEBP", ".webp"), (0, b"BM", ".bmp"), (4, b"ftypheic", ".heic"), (4, b"ftypavif", ".avif"),
    (4, b"ftypqt", ".mov"), (4, b"ftyp", ".mp4"), (0, b"\x1a\x45\xdf\xa3", ".mkv"), (8, b"AVI ", ".avi"),
    (0, b"\x30\x26\xb2\x75\x8e\x66\xcf\x11", ".wmv"), (0, b"FLV", ".flv"),
    (0, b"ID3", ".mp3"), (0, b"\xff\xfb", ".mp3"), (0, b"fLaC", ".flac"), (0, b"OggS", ".ogg"),
    (8, b"WAVE", ".wav"), (0, b"%PDF", ".pdf"), (0, b"Rar!\x1a\x07", ".rar"),
    (0, b"7z\xbc\xaf\x27\x1c", ".7z"), (0, b"\x1f\x8b", ".gz"), (0, b"MZ", ".exe"),
    (0, b"\xd0\xcf\x11\xe0", ".doc"), (0, b"SQLite format 3", ".db"), (0, b"{\\rtf", ".rtf"),
    (0, b"wOFF", ".woff"), (0, b"\x00\x01\x00\x00\x00", ".ttf"), (0, b"OTTO", ".otf"),
    (0, b"d8:announce", ".torrent"), (0, b"8BPS", ".psd"), (0, b"\x00\x00\x01\x00", ".ico"),
]


def sniff_extension(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return None
    if len(head) < 4:
        return None
    if head[:2] == b"PK":
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
        except (zipfile.BadZipFile, OSError):
            return ".zip"
        low = [n.lower() for n in names]
        if "word/document.xml" in low:
            return ".docx"
        if "xl/workbook.xml" in low:
            return ".xlsx"
        if "ppt/presentation.xml" in low:
            return ".pptx"
        if "mimetype" in low and any(n.endswith(".opf") for n in low):
            return ".epub"
        imgs = sum(1 for n in low if os.path.splitext(n)[1] in IMAGE_EXT)
        if names and imgs / len(names) > 0.8 and imgs >= 3:
            return ".cbz"
        return ".zip"
    for off, magic, ext in MAGIC:
        if head[off:off + len(magic)] == magic:
            return ext
    # Plain text?
    try:
        txt = head.decode("utf-8")
    except UnicodeDecodeError:
        try:
            txt = head.decode("utf-16")
        except UnicodeDecodeError:
            return None
    printable = sum(c.isprintable() or c in "\r\n\t" for c in txt) / max(1, len(txt))
    if printable > 0.95:
        s = txt.lstrip()
        if s.startswith("{") or s.startswith("["):
            return ".json"
        if s.lower().startswith("<!doctype html") or s.lower().startswith("<html"):
            return ".html"
        if s.startswith("<?xml"):
            return ".xml"
        return ".txt"
    return None


# ------------------------------------------------------------------------------------------
# Packing evidence for the AI
# ------------------------------------------------------------------------------------------

def contact_sheet(images: list, cols: int = 3, cell: int = 320):
    """Tile several frames/pages into one picture (one image = fewer tokens for the AI)."""
    from PIL import Image
    images = [i for i in images if i is not None]
    if not images:
        return None
    if len(images) == 1:
        im = images[0].copy()
        im.thumbnail((cell * 2, cell * 2))
        return im
    cols = min(cols, len(images))
    rows = (len(images) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell, rows * cell), (24, 24, 24))
    for k, im in enumerate(images):
        t = im.convert("RGB")
        t.thumbnail((cell - 4, cell - 4))
        x, y = (k % cols) * cell, (k // cols) * cell
        sheet.paste(t, (x + (cell - t.width) // 2, y + (cell - t.height) // 2))
    return sheet


def jpeg_b64(img, max_side: int = 768, quality: int = 82) -> str:
    import base64
    im = img.convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode()


TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".log", ".ini", ".cfg",
            ".yaml", ".yml", ".srt", ".ass", ".nfo", ".py", ".js", ".bat", ".ps1", ".sql", ".rtf"}


def text_snippet(path: str, limit: int = 1200) -> str:
    """First characters of a text-like file, or of the text inside a .docx/.pptx."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".docx", ".pptx", ".xlsx"):
            import re
            with zipfile.ZipFile(path) as z:
                parts = [n for n in z.namelist() if n.startswith(("word/document", "ppt/slides/slide",
                                                                  "xl/sharedStrings"))][:6]
                xml = " ".join(z.read(n).decode("utf-8", "ignore") for n in parts)
            return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", xml)).strip()[:limit]
        if ext == ".pdf":
            with open(path, "rb") as f:
                raw = f.read(200_000).decode("latin-1", "ignore")
            import re
            title = re.search(r"/Title\s*\(([^)]{1,200})\)", raw)
            return f"PDF title: {title.group(1)}" if title else ""
        with open(path, "rb") as f:
            head = f.read(limit * 2)
        txt = head.decode("utf-8", "ignore")
        printable = sum(c.isprintable() or c in "\r\n\t" for c in txt) / max(1, len(txt))
        return txt[:limit] if printable > 0.9 else ""
    except Exception:
        return ""

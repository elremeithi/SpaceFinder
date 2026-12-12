"""Local vision AI: an ONNX image classifier that runs on the CPU, fully offline.

Model: MobileNetV2 (GantMan/nsfw_model, MIT) with 5 classes:
    drawings  - anime / cartoons / art (safe)
    hentai    - explicit drawn content
    neutral   - ordinary photos
    porn      - explicit real content
    sexy      - suggestive real content (gravure, lingerie, swimwear)
Also includes helpers to look inside images, videos and comic archives.
"""
from __future__ import annotations

import io
import os
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path

LABELS = ("drawings", "hentai", "neutral", "porn", "sexy")
MODEL_PATH = Path(__file__).parent / "models" / "nsfw_mobilenet.onnx"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".jfif", ".avif",
             ".heic", ".heif"}


class VisionUnavailable(Exception):
    pass


@dataclass
class Probs:
    drawings: float = 0.0
    hentai: float = 0.0
    neutral: float = 1.0
    porn: float = 0.0
    sexy: float = 0.0

    @property
    def explicit(self) -> float:
        return self.hentai + self.porn

    @property
    def drawn(self) -> float:
        return self.drawings + self.hentai

    def top(self) -> str:
        return max(LABELS, key=lambda k: getattr(self, k))

    def short(self) -> str:
        t = self.top()
        return f"{t} {getattr(self, t) * 100:.0f}%"

    @staticmethod
    def mean(items: list["Probs"]) -> "Probs":
        if not items:
            return Probs()
        n = len(items)
        return Probs(*(sum(getattr(p, k) for p in items) / n for k in LABELS))


class VisionModel:
    _lock = threading.Lock()

    def __init__(self, path: Path = MODEL_PATH):
        try:
            import numpy as np  # noqa: F401
            import onnxruntime as ort
            from PIL import Image  # noqa: F401
        except ImportError as e:
            raise VisionUnavailable(f"Local AI libraries missing ({e.name}). "
                                    "Run: pip install onnxruntime pillow numpy") from e
        if not path.exists():
            raise VisionUnavailable(f"Model file not found: {path}")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(str(path), sess_options=opts,
                                            providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name

    def classify(self, img) -> Probs:
        """img: PIL.Image"""
        import numpy as np
        from PIL import Image
        if img.mode not in ("RGB",):
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
                bg.alpha_composite(img)
                img = bg
            img = img.convert("RGB")
        x = np.asarray(img.resize((224, 224), Image.BILINEAR), dtype=np.float32)[None] / 255.0
        with self._lock:
            out = self.session.run(None, {self.input_name: x})[0][0]
        return Probs(*(float(v) for v in out))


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


def colorfulness(img) -> float:
    """0 = black & white page (manga), ~1+ = full color."""
    import numpy as np
    a = np.asarray(img.convert("RGB").resize((128, 128)), dtype=np.float32)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    rg, yb = r - g, 0.5 * (r + g) - b
    return float((np.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * np.sqrt(rg.mean() ** 2 + yb.mean() ** 2)) / 50.0)


def flatness(img) -> float:
    """Share of pixels in large flat-color regions - high for anime/cartoons, low for photos."""
    import numpy as np
    a = np.asarray(img.convert("RGB").resize((160, 160)), dtype=np.int16)
    dx = np.abs(np.diff(a, axis=1)).sum(axis=2)
    dy = np.abs(np.diff(a, axis=0)).sum(axis=2)
    return float(((dx[:-1, :] < 6) & (dy[:, :-1] < 6)).mean())


@dataclass
class VideoInfo:
    width: int = 0
    height: int = 0
    duration: float = 0.0       # seconds (0 if unknown)
    frames: list = None         # sampled PIL frames


def probe_video(path: str, samples: int = 6) -> VideoInfo:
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
            img.thumbnail((448, 448))
            info.frames.append(img)
        if not positions:  # unknown length (some MKVs): read the first frames sparsely
            for i in range(samples * 60):
                ok, frame = cap.read()
                if not ok:
                    break
                if i % 60 == 30:
                    img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    img.thumbnail((448, 448))
                    info.frames.append(img)
    except Exception:
        pass
    finally:
        cap.release()
    return info


def comic_pages(path: str, count: int = 6) -> list:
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
                        img, _ = open_image(z.read(names[i]), 512)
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

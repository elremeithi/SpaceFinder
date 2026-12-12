"""Deep file sorter - decides a two-level destination (Category / Sub-category) for every
file and folder, using the local vision AI plus filename intelligence. 100% offline.

Adult content goes into a twin folder right next to the normal one, e.g.
    Videos/Anime        +  Videos/Anime 18p
    Comics & Manga/Manga  +  Comics & Manga/Manga 18p
    Videos/Music Videos +  Videos/Music Videos 18p
(or, by setting, "Videos" + "Videos 18p" at the top level, or everything under one "18p" folder).

Examples (default placement)
    wallpaper.jpg (3840x2160, photo)        -> Pictures / Wallpapers
    anime wallpaper (drawn, safe)           -> Pictures / Anime Wallpapers
    anime wallpaper (drawn, explicit)       -> Pictures / Anime Wallpapers 18p
    Show.Name.S01E02.1080p.mkv              -> Videos / TV Shows / Show Name
    [Group] Frieren - 05 [1080p].mkv        -> Videos / Anime / Frieren
    Movie.Title.2019.1080p.BluRay.mkv       -> Videos / Movies
    explicit clip                           -> Videos / Clips 18p
    swimsuit photo-set                      -> Pictures / Photos 18p
    Batman 001.cbz (color)                  -> Comics & Manga / Comics
    manga vol 3.cbz (black & white)         -> Comics & Manga / Manga
    explicit doujin.cbz                     -> Comics & Manga / Manga 18p
"""
from __future__ import annotations

import os
import re
import time
from collections import Counter
from dataclasses import dataclass
from typing import Callable

from . import vision
from .ai import SmartEngine
from .organizer import EXT_TO_CAT, OTHER, PlanItem

# ---------------------------------------------------------------- taxonomy

TOP = {
    "Images": "Pictures", "Videos": "Videos", "Music": "Music", "Documents": "Documents",
    "PDFs": "Documents", "Spreadsheets": "Documents", "Presentations": "Documents",
    "Ebooks": "Books", "Archives": "Archives", "Installers": "Software",
    "Disk Images": "Software", "Code": "Code", "Fonts": "Fonts", "Design & 3D": "Design & 3D",
    "Torrents": "Torrents", OTHER: "Other",
}
DOC_SUB = {"Documents": "Word & Text", "PDFs": "PDFs", "Spreadsheets": "Spreadsheets",
           "Presentations": "Presentations", "Ebooks": "Ebooks", "Installers": "Installers",
           "Disk Images": "Disk Images"}
COMIC_EXT = {".cbz", ".cbr", ".cb7", ".cbt"}
COMICS_TOP = "Comics & Manga"

SENSITIVITY = {"Strict (flag more)": 0.45, "Balanced": 0.6, "Relaxed (flag less)": 0.78}

ADULT_WORDS = re.compile(
    r"(?<![a-z])(hentai|nsfw|xxx|porn|porno|r-?18|18\+|jav|uncensored|doujin(?:shi)?|futanari|futa|"
    r"onlyfans|fansly|brazzers|nude|nudes|naked|sex|erotic|eroge|ahegao|lewd|rule ?34|r34|"
    r"nhentai|e-?hentai|hanime|fakku)(?![a-z])", re.I)
DRAWN_ADULT_WORDS = re.compile(r"(?<![a-z])(hentai|doujin(?:shi)?|futa(?:nari)?|ahegao|nhentai|"
                               r"e-?hentai|hanime|fakku|eroge|r34|rule ?34)(?![a-z])", re.I)
GRAVURE_WORDS = re.compile(r"(?<![a-z])(gravure|bikini|swimsuit|lingerie|boudoir)(?![a-z])", re.I)
ECCHI_WORDS = re.compile(r"(?<![a-z])(ecchi|fanservice|oppai)(?![a-z])", re.I)
COMIKET = re.compile(r"^\(C\d{2,3}\)|\(COMIC1|\[(?:[^\]]*)\]\s*\(", re.I)
AV_CODE = re.compile(r"^(?!IMG|VID|DSC|PXL|MOV|MVI|DJI|GOPR|SCAN|PAGE|WP|ISO|CAM|REC|CH|EP|S\d)"
                     r"([A-Z]{2,6})-(\d{3,5})(?:[A-Z]{0,2})(?:[\s._\-\[]|$)")

TV_RE = re.compile(r"[Ss](\d{1,2})[ ._-]?[Ee](\d{1,3})|(?<!\d)(\d{1,2})x(\d{2,3})(?!\d)|"
                   r"\bSeason[ ._-]?\d+|\bEpisode[ ._-]?\d+|\bEp[ ._-]?\d{1,3}\b", re.I)
ANIME_RE = re.compile(r"^\[[^\]]+\][ _]*(.+?)[ _]+-[ _]+(\d{1,4})(?:v\d)?(?:[ _]|\(|\[|\.|$)")
YEAR_RE = re.compile(r"(?:^|[\s.(\[_-])((?:19[3-9]|20[0-4])\d)(?:[\s.)\]_-]|$)")
QUALITY_RE = re.compile(r"\b(2160p|1080p|720p|480p|4k|uhd|bluray|blu-ray|brrip|bdrip|web-?dl|webrip|"
                        r"hdrip|dvdrip|hdtv|x264|x265|h\.?264|h\.?265|hevc|remux|10bit|aac|dts)\b", re.I)
CAMERA_VID = re.compile(r"^(VID|MOV|MVI|PXL|GOPR|GH0\d|GX0\d|DJI)[_-]?\d", re.I)
MUSIC_VIDEO = re.compile(r"(official (?:music )?video|music video|\bm/?v\b|\bpv\b|lyrics? video|\blyrics\b|"
                         r"\(official\)|\bvevo\b|live (?:at|in|performance)|\bconcert\b|dance practice|"
                         r"\bfancam\b|choreography)", re.I)
PLACEMENTS = {"Next to each folder (Anime + Anime 18p)": "sub",
              "Next to each main folder (Videos + Videos 18p)": "top",
              "All in one 18p folder": "root"}
SCREENREC = re.compile(r"(screen ?record|screencast|obs|replay|highlight|clip_|nvidia|shadowplay|"
                       r"bandicam|recording)", re.I)
MANGA_WORDS = re.compile(r"(manga|manhwa|manhua|raw|scan(?:lation)?|ch(?:apter)?[ ._]?\d|vol(?:ume)?[ ._]?\d|"
                         r"tankoubon|[\u3040-\u30ff\u4e00-\u9fff])", re.I)
WEBTOON_WORDS = re.compile(r"(webtoon|manhwa|toon)", re.I)
MEANINGLESS = re.compile(
    r"^([0-9a-f]{12,}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\d{6,}|"
    r"(download|file|image|img|unnamed|untitled|video|new|temp|tmp|document|picture|photo|pic|"
    r"new folder|folder|new folder \(\d+\)|nouveau dossier|neuer ordner|asdf+|test|stuff|misc|random|"
    r"[a-z0-9]{1,2})([ _-]?\(?\d*\)?)?)$", re.I)
CODE_MARKERS = {".git", "package.json", "pyproject.toml", "setup.py", "cargo.toml", "go.mod",
                "pom.xml", "build.gradle", ".sln", "makefile", "cmakelists.txt", ".vscode", ".idea",
                "requirements.txt", "composer.json", "gemfile"}
SCREEN_SIZES = {(1920, 1080), (2560, 1440), (3840, 2160), (1366, 768), (1536, 864), (1440, 900),
                (1280, 720), (1600, 900), (1280, 800), (1680, 1050), (2560, 1600), (2880, 1800),
                (3440, 1440), (1170, 2532), (1080, 2400), (1179, 2556), (1284, 2778), (1080, 2340)}

VIDEO_EXT = {e for e, c in EXT_TO_CAT.items() if c == "Videos"}
AUDIO_EXT = {e for e, c in EXT_TO_CAT.items() if c == "Music"}
IMAGE_EXT = {e for e, c in EXT_TO_CAT.items() if c == "Images"}


def clean_title(s: str) -> str:
    s = re.sub(r"[._]+", " ", s)
    s = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", s)
    s = re.sub(r"\s+-\s*$", "", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" -_.")
    if s and (s.islower() or s.isupper()):
        s = s.title()
    return s[:60]


def is_meaningless(stem: str) -> bool:
    return bool(MEANINGLESS.match(stem.strip()))


@dataclass
class Verdict:
    category: str
    reason: str
    new_name: str = ""
    adult: str = ""        # "", "Hentai", "Adult", "Gravure", "Ecchi"
    tidy: bool = False     # new_name is a cleaned-up version of a messy (scene-style) name
    extra: str = ""        # series sub-folder appended to the category (e.g. the show name)


class DeepSorter:
    def __init__(self, use_vision: bool = True, tag: str = "18p", place: str = "sub",
                 sensitivity: str = "Balanced", fix_extensions: bool = True,
                 rename_meaningless: bool = False, adult_root: bool = False, tag_names: bool = False):
        self.tag = tag.strip() or "18p"
        self.place = "root" if adult_root else (place if place in ("sub", "top", "root") else "sub")
        self.T = SENSITIVITY.get(sensitivity, 0.6)
        self.fix_ext = fix_extensions
        self.rename = rename_meaningless
        self.tag_names = tag_names
        self.model = None
        self.model_error = ""
        if use_vision:
            try:
                self.model = vision.VisionModel()
            except vision.VisionUnavailable as e:
                self.model_error = str(e)
        self.smart = SmartEngine()

    @property
    def model_status(self) -> str:
        if self.model:
            return "Local AI vision model active (CPU, offline)"
        return f"Vision model off - using names only. {self.model_error}".strip()

    # ------------------------------------------------------------- category helpers
    def path(self, top: str, sub: str, adult: str = "", extra: str = "") -> str:
        """Safe items:  Top/Sub[/extra].  Adult items get the twin folder (tag = e.g. "18p"):
            sub  -> Top/Sub 18p[/extra]     Videos/Anime  +  Videos/Anime 18p
            top  -> Top 18p/Sub[/extra]     Videos/Anime  +  Videos 18p/Anime
            root -> 18p/Top/Sub[/extra]     everything adult under one folder"""
        t = self.tag
        if not adult:
            p = f"{top}/{sub}"
        elif self.place == "top":
            p = f"{top} {t}/{sub}"
        elif self.place == "root":
            p = f"{t}/{top}/{sub}"
        else:
            p = f"{top}/{sub} {t}"
        return p + (f"/{extra}" if extra else "")

    def adult_from_probs(self, p: vision.Probs, drawn_hint: bool = False) -> str:
        T = self.T
        if p.explicit >= T:
            return "Hentai" if (p.hentai >= p.porn or drawn_hint) else "Adult"
        if p.sexy >= T + 0.1 and p.sexy > p.drawings:
            return "Gravure"
        return ""

    def adult_from_name(self, text: str, video: bool = False) -> str:
        if DRAWN_ADULT_WORDS.search(text):
            return "Hentai"
        if ADULT_WORDS.search(text):
            return "Adult"
        if video and AV_CODE.match(os.path.basename(text)):
            return "Adult"
        if GRAVURE_WORDS.search(text):
            return "Gravure"
        if ECCHI_WORDS.search(text):
            return "Ecchi"
        return ""

    def aggregate(self, probs: list[vision.Probs], drawn_hint=False, strict=False,
                  flat: float | None = None) -> tuple[str, vision.Probs, bool]:
        """Combine several frames/pages -> (adult kind, mean probs, is_drawn).
        strict: line-art pages (manga) score higher on 'hentai' even when safe, so need more evidence.
        flat: mean flatness of the frames - anime has big flat-color areas, live action doesn't."""
        if not probs:
            return "", vision.Probs(), False
        m = vision.Probs.mean(probs)
        T = self.T + (0.12 if strict else 0.0)
        expl = sum(1 for p in probs if p.explicit >= T)
        strong = sum(1 for p in probs if p.explicit >= min(0.95, T + 0.25))
        sexy = sum(1 for p in probs if p.sexy >= T + 0.1)
        drawn = drawn_hint or (m.drawn >= 0.5 and m.drawings >= m.neutral * 0.8 and (flat is None or flat >= 0.25))
        kind = ""
        if strong >= 1 and len(probs) <= 2 or expl >= max(2, round(len(probs) * 0.25)) or strong >= 2:
            kind = "Hentai" if drawn or m.hentai >= m.porn else "Adult"
        elif sexy >= max(2, round(len(probs) * 0.3)) and not drawn:
            kind = "Gravure"
        return kind, m, drawn

    # ------------------------------------------------------------- files
    def analyze_file(self, item: PlanItem) -> None:
        name = item.name
        stem, ext = os.path.splitext(name)
        ext = ext.lower()
        notes = []

        final_ext = ext
        if not (ext in EXT_TO_CAT or ext in COMIC_EXT):
            real = vision.sniff_extension(item.src)
            if real:
                notes.append(f"Unknown file - contents are {real[1:].upper()}")
                if not ext:
                    stem, final_ext = name, real
                    if self.fix_ext:
                        item.new_name = name + real
                ext = real
            else:
                item.category, item.reason, item.source = "Other/Unknown Files", "Couldn't identify contents", "ai"
                return

        if ext in COMIC_EXT or (ext == ".zip" and vision.comic_page_count(item.src) >= 8):
            v = self.comic(item.src, stem, ext)
        elif ext in IMAGE_EXT:
            v = self.image(item.src, stem, ext)
        elif ext in VIDEO_EXT:
            v = self.video(item.src, stem, ext, item.size)
        else:
            v = self.other(item, stem, ext)
        item.category, item.source = v.category, "ai"
        item.reason = "; ".join(notes + [v.reason])
        if self.rename and v.new_name and (is_meaningless(stem) or v.tidy):
            item.new_name = v.new_name + final_ext
        item.adult = v.adult

    def image(self, path: str, stem: str, ext: str) -> Verdict:
        try:
            img, info = vision.open_image(path)
        except Exception:
            return Verdict("Pictures/Other Images", "Image couldn't be opened (maybe corrupt)")
        w, h = info.width, info.height
        landscape_wall = w >= 1920 and h >= 1000 and 1.5 <= w / max(h, 1) <= 3.6
        phone_wall = h >= 1800 and w >= 1000 and 1.7 <= h / max(w, 1) <= 2.4
        size_txt = f"{w}x{h}"
        name_adult = self.adult_from_name(stem)
        topic = next((t for t, rx in self.smart.TOPIC_RULES
                      if t in ("Screenshots", "Camera Photos", "WhatsApp Media", "Wallpapers", "Memes")
                      and rx.search(stem)), "")

        probs, drawn, kind = None, False, ""
        if self.model:
            frames = vision.gif_frames(path) if info.animated else [img]
            plist = [self.model.classify(f) for f in frames]
            flat = vision.flatness(img)
            kind, probs, drawn = self.aggregate(plist, drawn_hint=False)
            if len(plist) == 1:
                kind = self.adult_from_probs(probs)
            drawn = probs.drawn >= 0.4 or (probs.drawn >= 0.25 and flat > 0.45)
            if kind == "Hentai" and not drawn and probs.porn > probs.hentai:
                kind = "Adult"
        kind = kind or name_adult
        ai_txt = f"AI: {probs.short()}" if probs else "by name"

        is_screen = topic == "Screenshots" or ((w, h) in SCREEN_SIZES and ext == ".png" and not info.camera
                                               and not drawn)
        if info.animated:
            base = "GIFs"
        elif is_screen and not kind:
            return Verdict("Pictures/Screenshots", f"Screenshot {size_txt}", self.name_for("Screenshot", info))
        elif topic == "Wallpapers" or landscape_wall or phone_wall:
            base = "Wallpapers"
        elif info.camera or topic == "Camera Photos":
            base = "Camera Photos"
        elif topic == "WhatsApp Media":
            base = "WhatsApp Media"
        elif probs and drawn:
            base = "Anime & Art"
        elif ext == ".ico" or (w <= 256 and h <= 256 and w == h):
            base = "Icons"
        elif probs:
            base = "Photos"
        else:
            base = "Other Images"

        if base == "Wallpapers" and drawn:
            base = "Anime Wallpapers"
        if kind:
            if kind == "Gravure" and drawn:
                kind = "Ecchi"
            return Verdict(self.path("Pictures", base, kind),
                           f"{kind} content ({ai_txt}) - {size_txt}", adult=kind)
        prefix = {"Wallpapers": "Wallpaper", "Anime Wallpapers": "Anime Wallpaper", "Camera Photos": "Photo",
                  "Photos": "Photo", "Anime & Art": "Art", "GIFs": "GIF"}.get(base, "Image")
        new = self.name_for(prefix, info)
        why = {"Wallpapers": "wallpaper-sized", "Anime Wallpapers": "drawn, wallpaper-sized",
               "Camera Photos": f"camera: {info.camera or 'name'}", "Anime & Art": "drawn art",
               "GIFs": "animated"}.get(base, base.lower())
        return Verdict(f"Pictures/{base}", f"{why} {size_txt} ({ai_txt})", new)

    @staticmethod
    def name_for(prefix: str, info: vision.ImageInfo) -> str:
        if info.taken and re.match(r"\d{4}:\d\d:\d\d \d\d:\d\d:\d\d", info.taken):
            d, t = info.taken.split(" ")
            return f"{prefix} {d.replace(':', '-')} {t.replace(':', '')}"
        return f"{prefix} {info.width}x{info.height}"

    def video(self, path: str, stem: str, ext: str, size: int) -> Verdict:
        anime = ANIME_RE.match(stem)
        tv = TV_RE.search(stem)
        year = YEAR_RE.search(stem)
        quality = QUALITY_RE.search(stem)
        name_adult = self.adult_from_name(stem, video=True)

        info = vision.probe_video(path, samples=8) if self.model else vision.VideoInfo(frames=[])
        kind, m, drawn = "", None, False
        if self.model and info.frames:
            flat = sum(vision.flatness(f) for f in info.frames) / len(info.frames)
            kind, m, drawn = self.aggregate([self.model.classify(f) for f in info.frames],
                                            drawn_hint=bool(anime), flat=flat)
        kind = kind or name_adult
        dur = info.duration
        ai_txt = f"AI: {m.short()} over {len(info.frames)} frames" if m else "by name"
        dur_txt = f"{dur / 60:.0f} min" if dur else ""

        is_movie = bool((year and quality) or (dur >= 60 * 60) or (not dur and size > 1.2e9))
        nn, tidy, extra = "", False, ""
        if anime or (drawn and (tv or (dur and dur < 40 * 60))):
            extra = clean_title(anime.group(1)) if anime else clean_title(stem[:tv.start()] if tv else "")
            base, why = "Anime", f"Anime episode{(' of ' + extra) if extra else ''}"
        elif tv:
            extra = clean_title(stem[:tv.start()])
            base, why = "TV Shows", f"TV episode{(' of ' + extra) if extra else ''}"
        elif is_movie:
            title = clean_title(stem[:year.start()]) if year else ""
            nn = f"{title} ({year.group(1)})" if title and year else ""
            tidy = bool(nn and quality)
            base, why = "Movies", f"Movie {dur_txt}"
        elif MUSIC_VIDEO.search(stem):
            base, why = "Music Videos", "Music video"
        elif CAMERA_VID.match(stem):
            base, why = "Camera Videos", "Phone/camera recording"
        elif SCREENREC.search(stem):
            base, why = "Screen Recordings", "Screen/game recording"
        elif drawn:
            base, why = "Animation", "Animated video"
        else:
            base, why = "Clips", f"Video clip {dur_txt}"
        why = f"{why.strip()} ({ai_txt})"
        if kind:
            if drawn:
                kind = "Ecchi" if kind in ("Gravure", "Ecchi") else "Hentai"
            return Verdict(self.path("Videos", base, kind, extra), f"{kind} - {why}", nn, adult=kind,
                           tidy=tidy, extra=extra)
        return Verdict(self.path("Videos", base, extra=extra), why, nn, tidy=tidy, extra=extra)

    def comic(self, path: str, stem: str, ext: str) -> Verdict:
        name_adult = self.adult_from_name(stem)
        manga_hint = bool(MANGA_WORDS.search(stem)) or bool(COMIKET.search(stem))
        webtoon_hint = bool(WEBTOON_WORDS.search(stem))
        pages = vision.comic_pages(path) if (self.model and ext != ".cbr") else []
        kind, m, color = "", None, 1.0
        tall = False
        if pages:
            inner = pages[1:] or pages
            color = sorted(vision.colorfulness(p) for p in inner)[len(inner) // 2]
            tall = sum(1 for p in pages if p.height / max(p.width, 1) > 2.3) >= len(pages) / 2
            if self.model:
                kind, m, _ = self.aggregate([self.model.classify(p) for p in pages], drawn_hint=True, strict=True)
        kind = kind or name_adult
        if kind in ("Adult",) and pages:
            kind = "Hentai"
        if webtoon_hint or tall:
            sub = "Webtoons"
        elif manga_hint or (pages and color < 0.25):
            sub = "Manga"
        else:
            sub = "Comics"
        ai_txt = f"AI: {m.short()} over {len(pages)} pages" if m else "by name"
        style = "black & white" if pages and color < 0.25 else ("color" if pages else "")
        if kind:
            kind = {"Gravure": "Ecchi"}.get(kind, kind)
            return Verdict(self.path(COMICS_TOP, sub, kind), f"{kind} {sub.lower()} ({ai_txt})", adult=kind)
        return Verdict(f"{COMICS_TOP}/{sub}", f"{style} {sub.lower()} ({ai_txt})".strip())

    def other(self, item: PlanItem, stem: str, ext: str) -> Verdict:
        flat = EXT_TO_CAT.get(ext, OTHER)
        if flat == "Music":
            return Verdict("Music/Songs", "Audio file")
        topic = ""
        for t, rx in self.smart.TOPIC_RULES:
            allowed = self.smart.TOPIC_ALLOWED_TYPES.get(t, self.smart.TOPIC_OVERRIDABLE)
            if flat in allowed and rx.search(stem):
                topic = t
                break
        top = TOP.get(flat, "Other")
        if ext == ".pdf" and self.adult_from_name(stem) in ("Hentai", "Adult"):
            return Verdict(self.path(COMICS_TOP, "Manga", "Hentai"), "Adult PDF (by name)", adult="Hentai")
        if topic and top in ("Documents", "Software"):
            return Verdict(f"{top}/{topic}", f"{topic} (by name)")
        sub = DOC_SUB.get(flat)
        return Verdict(f"{top}/{sub}" if sub else top, f"{flat} file")

    # ------------------------------------------------------------- folders
    def analyze_folder(self, item: PlanItem, cancelled: Callable[[], bool] = lambda: False) -> None:
        files, markers = [], set()
        for root, dirs, fs in os.walk(item.src):
            markers |= {d.lower() for d in dirs} | {f.lower() for f in fs}
            for f in fs:
                p = os.path.join(root, f)
                try:
                    files.append((p, os.path.getsize(p)))
                except OSError:
                    pass
            if len(files) > 3000 or cancelled():
                break
        item.size = sum(s for _, s in files)
        name = item.name
        generic = is_meaningless(name)
        if markers & CODE_MARKERS or sum(1 for m in markers if m.endswith(".sln")):
            item.category, item.reason, item.include = "Code", "Code project - left in place", False
            return
        if not files:
            item.category, item.reason, item.include = "Other", "Empty folder (see Junk Finder)", False
            return
        exts = Counter(os.path.splitext(p)[1].lower() for p, _ in files)
        n = len(files)
        n_img = sum(c for e, c in exts.items() if e in IMAGE_EXT)
        n_vid = sum(c for e, c in exts.items() if e in VIDEO_EXT)
        n_aud = sum(c for e, c in exts.items() if e in AUDIO_EXT)
        n_comic = sum(c for e, c in exts.items() if e in COMIC_EXT)
        n_exe = exts.get(".exe", 0) + exts.get(".msi", 0)
        n_dll = exts.get(".dll", 0)
        item.source = "ai"

        def done(cat, why, new=""):
            item.category, item.reason = cat, why
            if new and new != name and (generic or self.rename):
                item.new_name = new

        if n_exe and (n_dll >= 3 or n_exe / n > 0.3):
            done("Software/Programs", f"Program folder ({n_exe} exe, {n_dll} dll)")
            return
        if n_comic / n > 0.5:
            sample = next(p for p, _ in files if os.path.splitext(p)[1].lower() in COMIC_EXT)
            v = self.comic(sample, name, os.path.splitext(sample)[1].lower())
            done(v.category, f"Comic collection ({n_comic} books) - {v.reason}")
            return
        if n_vid and (n_vid / n > 0.4 or sum(s for p, s in files if os.path.splitext(p)[1].lower() in VIDEO_EXT)
                      > 0.8 * item.size):
            vids = sorted((p for p, _ in files if os.path.splitext(p)[1].lower() in VIDEO_EXT),
                          key=lambda p: -os.path.getsize(p))
            eps = [p for p in vids if TV_RE.search(os.path.basename(p)) or ANIME_RE.match(os.path.basename(p))]
            first = vids[0]
            v = self.video(first, os.path.splitext(os.path.basename(first))[0], "", os.path.getsize(first))
            for extra in vids[1:3]:
                if v.adult or cancelled():
                    break
                v2 = self.video(extra, os.path.splitext(os.path.basename(extra))[0], "", os.path.getsize(extra))
                if v2.adult:
                    v = v2
            parts = v.category.split("/")
            if v.adult:
                cat = v.category[: -len(v.extra) - 1] if v.extra else v.category
                done(cat, f"Folder of {n_vid} videos - {v.reason}", v.extra)
            elif len(eps) >= 2 or (len(parts) > 2 and parts[1] in ("TV Shows", "Anime")):
                base = "Anime" if "Anime" in v.category else "TV Shows"
                b = os.path.basename(eps[0] if eps else first)
                a = ANIME_RE.match(b)
                t = TV_RE.search(b)
                show = clean_title(a.group(1)) if a else clean_title(b[:t.start()]) if t else ""
                done(f"Videos/{base}", f"{base[:-1] if base.endswith('s') else base} series ({n_vid} episodes)",
                     show)
            elif parts[1] == "Movies" or n_vid == 1:
                stem = os.path.splitext(os.path.basename(first))[0]
                y = YEAR_RE.search(stem) or YEAR_RE.search(name)
                title = clean_title((stem if YEAR_RE.search(stem) else name)[:y.start()]) if y else ""
                done("Videos/Movies", "Movie folder", f"{title} ({y.group(1)})" if title and y else "")
            else:
                done(v.category if len(parts) == 2 else "Videos/Clips", f"Folder of {n_vid} videos")
            return
        if n_aud / n > 0.5:
            stems = [os.path.splitext(os.path.basename(p))[0] for p, _ in files
                     if os.path.splitext(p)[1].lower() in AUDIO_EXT]
            pre = os.path.commonprefix(stems).strip(" -_.0123456789")
            done("Music/Albums", f"Music album ({n_aud} tracks)", clean_title(pre) if len(pre) >= 4 else "")
            return
        if n_img / n > 0.6:
            imgs = sorted(p for p, _ in files if os.path.splitext(p)[1].lower() in IMAGE_EXT)
            step = max(1, len(imgs) // 8)
            sample = imgs[::step][:8]
            pages, infos, probs = [], [], []
            for p in sample:
                if cancelled():
                    break
                try:
                    img, info = vision.open_image(p, 512)
                except Exception:
                    continue
                pages.append(img)
                infos.append(info)
                if self.model:
                    probs.append(self.model.classify(img))
            flat = sum(vision.flatness(p) for p in pages) / len(pages) if pages else None
            numbered0 = sum(1 for p in imgs if re.search(r"\d", os.path.basename(p))) / len(imgs) > 0.8
            kind, m, drawn = self.aggregate(probs, strict=numbered0, flat=flat) if probs else ("", None, False)
            kind = kind or self.adult_from_name(name)
            numbered = sum(1 for p in imgs if re.search(r"\d", os.path.basename(p))) / len(imgs) > 0.8
            portrait = sum(1 for i in infos if i.height / max(i.width, 1) > 1.25) >= len(infos) * 0.6 if infos else False
            tall = sum(1 for i in infos if i.height / max(i.width, 1) > 2.3) >= len(infos) * 0.5 if infos else False
            walls = sum(1 for i in infos if i.width >= 1920 and 1.5 <= i.width / max(i.height, 1) <= 3.6)
            camera = [i for i in infos if i.camera]
            ai_txt = f"AI: {m.short()}" if m else "by name"
            color = sorted(vision.colorfulness(p) for p in pages)[len(pages) // 2] if pages else 1
            if numbered and (portrait or tall) and len(imgs) >= 8 and not camera:
                sub = "Webtoons" if tall else ("Manga" if color < 0.25 or MANGA_WORDS.search(name) else "Comics")
                if kind:
                    kind = "Hentai" if sub != "Comics" else "Adult"
                    done(self.path(COMICS_TOP, sub, kind), f"{kind} {sub.lower()} chapter, {len(imgs)} pages ({ai_txt})")
                else:
                    done(f"{COMICS_TOP}/{sub}", f"{sub} chapter, {len(imgs)} pages ({ai_txt})")
                return
            if kind:
                base = (("Anime Wallpapers" if drawn else "Wallpapers") if walls >= len(infos) * 0.6
                        else "Anime & Art" if drawn else "Albums")
                if kind == "Gravure" and drawn:
                    kind = "Ecchi"
                done(self.path("Pictures", base, kind), f"{kind} image set, {len(imgs)} images ({ai_txt})")
                return
            if infos and walls >= len(infos) * 0.6:
                done(f"Pictures/{'Anime Wallpapers' if drawn else 'Wallpapers'}",
                     f"Wallpaper pack, {len(imgs)} images", f"Wallpaper Pack ({len(imgs)})")
                return
            if camera:
                dates = sorted(i.taken[:10].replace(":", "-") for i in infos if i.taken)
                label = (f"Photos {dates[0]}" + (f" to {dates[-1]}" if dates[-1] != dates[0] else "")) if dates else ""
                done("Pictures/Albums", f"Photo album, {len(imgs)} photos ({camera[0].camera})", label)
                return
            done(f"Pictures/{'Anime & Art' if drawn else 'Albums'}", f"Image folder, {len(imgs)} images ({ai_txt})")
            return
        # documents / mixed
        flat = Counter(EXT_TO_CAT.get(os.path.splitext(p)[1].lower(), OTHER) for p, _ in files).most_common(1)[0][0]
        top = TOP.get(flat, "Other")
        done(f"{top}/Folders" if top not in ("Other",) else "Other/Folders", f"Mostly {flat.lower()} ({n} files)")

    def tagged_name(self, item: PlanItem) -> str:
        """'clip.mp4' -> 'clip 18p.mp4', 'Some Folder' -> 'Some Folder 18p' (never doubled)."""
        name = item.new_name or item.name
        stem, ext = (name, "") if item.is_dir else os.path.splitext(name)
        if stem.lower().endswith(" " + self.tag.lower()) or stem.lower() == self.tag.lower():
            return item.new_name
        return f"{stem} {self.tag}{ext}"

    # ------------------------------------------------------------- whole plan
    def run(self, plan: list[PlanItem], progress: Callable[[str, int], None] | None = None,
            cancelled: Callable[[], bool] = lambda: False) -> None:
        start = time.time()
        files = [p for p in plan if not p.is_dir]
        # Smart project clustering for documents first (same as the quick organizer)
        self.smart.categorize([p for p in files if EXT_TO_CAT.get(os.path.splitext(p.name)[1].lower())
                               in ("Documents", "PDFs", "Spreadsheets", "Presentations", OTHER)], [])
        projects = {id(p): p.category for p in files if p.category.startswith("Project - ")}
        for i, item in enumerate(plan, 1):
            if cancelled():
                return
            if progress:
                progress(f"Analyzing {i}/{len(plan)}: {item.name}", i)
            try:
                if item.is_dir:
                    self.analyze_folder(item, cancelled)
                elif id(item) in projects:
                    item.category, item.source = f"Documents/{projects[id(item)]}", "ai"
                    item.reason = "Related files share a project name"
                else:
                    self.analyze_file(item)
            except Exception as e:  # never let one weird file stop the run
                item.reason = f"Couldn't analyze: {e}"
                item.category = item.category if "/" in item.category else "Other"
            if self.tag_names and item.adult and item.include:
                item.new_name = self.tagged_name(item)
        if progress:
            progress(f"Analyzed {len(plan)} items in {time.time() - start:.0f}s", len(plan))

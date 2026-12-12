"""AI organizer: a local vision-language model (Qwen 3.5 via Ollama, on the GPU) decides the
category, sub-folder, name and the 18p tag for every file and folder. This module only collects
evidence (a picture, video frames, comic pages, a text snippet, a folder listing) and applies
the model's answer - there are no hand-written sorting rules and no CPU classifier.

Tagged items go into a twin folder right next to the normal one, e.g.
    Videos/Anime          +  Videos/Anime 18p
    Comics & Manga/Manga  +  Comics & Manga/Manga 18p
(or "Videos" + "Videos 18p" at the top level, or everything under one "18p" folder).
"""
from __future__ import annotations

import os
import time
import zipfile
from collections import Counter
from typing import Callable

from . import vision
from .brain import BrainError, OllamaBrain
from .organizer import EXT_TO_CAT, PlanItem, sanitize_file_name, sanitize_folder_name

COMIC_EXT = {".cbz", ".cbr", ".cb7", ".cbt"}
COMICS_TOP = "Comics & Manga"
VIDEO_EXT = {e for e, c in EXT_TO_CAT.items() if c == "Videos"}
IMAGE_EXT = {e for e, c in EXT_TO_CAT.items() if c == "Images"} | vision.IMAGE_EXT
DOC_TEXT_EXT = {".docx", ".pptx", ".xlsx", ".pdf"}

PLACEMENTS = {"Next to each folder (Anime + Anime 18p)": "sub",
              "Next to each main folder (Videos + Videos 18p)": "top",
              "All in one 18p folder": "root"}
SENSITIVITY = {
    "Strict (flag more)": "When in doubt, tag it: any nudity, sexual or suggestive content, lingerie or "
                          "swimsuit focus, fan-service or adult titles count.",
    "Balanced": "Tag nudity, sexual content, hentai/porn, gravure and clearly suggestive or fan-service "
                "content. Ordinary photos, normal anime and normal beach photos are not tagged.",
    "Relaxed (flag less)": "Tag only clearly explicit content (nudity or sex, hentai, porn).",
}

TOPS = ["Pictures", "Videos", "Music", "Documents", COMICS_TOP, "Books", "Software", "Archives",
        "Code", "Fonts", "Design & 3D", "Torrents", "Games", "Other"]
GUIDE = """Main folders and typical sub-folders (reuse these names when they fit; invent a short clear one only if nothing fits):
- Pictures: Screenshots, Wallpapers, Anime Wallpapers, Camera Photos, Photos, Anime & Art, Memes, GIFs, Icons, Scans, WhatsApp Media, Albums
- Videos: Movies, TV Shows, Anime, Music Videos, Camera Videos, Screen Recordings, Animation, Clips, Tutorials
- Music: Songs, Albums, Podcasts, Audiobooks, Sound Effects
- Documents: Word & Text, PDFs, Spreadsheets, Presentations, Invoices & Receipts, Bank & Finance, School, Work, Personal IDs, Manuals, Notes
- Comics & Manga: Comics, Manga, Webtoons
- Books: Ebooks
- Software: Installers, Programs, Disk Images, Drivers, Mods
- Archives: Zip Files
- Code, Fonts, Design & 3D, Torrents, Games, Other: any fitting sub-folder"""

SCHEMA = {
    "type": "object",
    "properties": {
        "seen": {"type": "string"},
        "main": {"type": "string", "enum": TOPS},
        "sub": {"type": "string"},
        "series": {"type": "string"},
        "adult": {"type": "boolean"},
        "adult_type": {"type": "string", "enum": ["none", "hentai", "porn", "gravure", "ecchi", "other"]},
        "name": {"type": "string"},
        "rename": {"type": "boolean"},
        "extension": {"type": "string"},
        "leave": {"type": "boolean"},
    },
    "required": ["seen", "main", "sub", "series", "adult", "adult_type", "name", "rename", "extension", "leave"],
}


def system_prompt(tag: str, sensitivity: str, siblings: list[str]) -> str:
    sib = "\n".join(siblings[:150])
    return f"""You are the file organizer of Space Finder. You run locally and decide where each file or folder goes.
Look at the picture (a thumbnail, video frames in a grid, comic pages or samples from a folder) and the details, then answer in JSON:
- seen: what the content actually is, under 20 words.
- main + sub: the destination folder.
{GUIDE}
- series: for TV/anime episodes the show name, for comic/manga issues the series, for songs the album if obvious; else "".
- adult: true if the item must get the "{tag}" tag. {SENSITIVITY.get(sensitivity, SENSITIVITY['Balanced'])}
  The user tags these items to isolate and delete them later. Judge mainly from what you SEE, plus the name.
- adult_type: hentai (drawn explicit), porn (real explicit), gravure (real suggestive), ecchi (drawn suggestive), other, or none.
- name: a short descriptive name without extension (e.g. "Sunset over lake", "Frieren S01E05", "Invoice Amazon 2024-03").
- rename: true only if the current name is meaningless or messy (random hashes, "New folder (3)", "download (7)") and your name is clearly better.
- extension: for a file whose extension is missing or wrong, the correct one like ".jpg"; else "".
- leave: true only for things that must not be moved (a code project, an installed program or game folder).
Other items in the same folder (context - e.g. files of one project belong together):
{sib}"""


class AISorter:
    def __init__(self, brain: OllamaBrain, tag: str = "18p", place: str = "sub",
                 sensitivity: str = "Balanced", fix_extensions: bool = True,
                 rename_meaningless: bool = False, tag_names: bool = False):
        self.brain = brain
        self.tag = tag.strip() or "18p"
        self.place = place if place in ("sub", "top", "root") else "sub"
        self.sensitivity = sensitivity
        self.fix_ext = fix_extensions
        self.rename = rename_meaningless
        self.tag_names = tag_names
        self.used: Counter = Counter()

    @property
    def model_status(self) -> str:
        return self.brain.status

    # ------------------------------------------------------------- destination
    def path(self, top: str, sub: str, adult: str = "", extra: str = "") -> str:
        """Safe items:  Top/Sub[/extra].  Tagged items get the twin folder (tag e.g. "18p"):
            sub  -> Top/Sub 18p[/extra]     Videos/Anime  +  Videos/Anime 18p
            top  -> Top 18p/Sub[/extra]     Videos/Anime  +  Videos 18p/Anime
            root -> 18p/Top/Sub[/extra]     everything tagged under one folder"""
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

    def tagged_name(self, item: PlanItem) -> str:
        """'clip.mp4' -> 'clip 18p.mp4', 'Some Folder' -> 'Some Folder 18p' (never doubled)."""
        name = item.new_name or item.name
        stem, ext = (name, "") if item.is_dir else os.path.splitext(name)
        if stem.lower().endswith(" " + self.tag.lower()) or stem.lower() == self.tag.lower():
            return item.new_name
        return f"{stem} {self.tag}{ext}"

    # ------------------------------------------------------------- evidence (reading only)
    @staticmethod
    def _size(n: float) -> str:
        for u in ("B", "KB", "MB", "GB"):
            if n < 1024:
                return f"{n:.0f} {u}"
            n /= 1024
        return f"{n:.1f} TB"

    def file_evidence(self, item: PlanItem) -> tuple[list[str], list]:
        ext = os.path.splitext(item.name)[1].lower()
        lines = [f"FILE: {item.name}", f"Size: {self._size(item.size)}"]
        pics = []
        if not (ext in EXT_TO_CAT or ext in COMIC_EXT):
            real = vision.sniff_extension(item.src)
            lines.append(f"Extension {'missing' if not ext else 'unknown'}; file header says: {real or 'unknown binary'}")
            if real:
                ext = real
            else:
                try:
                    with open(item.src, "rb") as f:
                        lines.append("First bytes: " + f.read(48).hex(" "))
                except OSError:
                    pass
        try:
            if ext in COMIC_EXT or (ext == ".zip" and vision.comic_page_count(item.src) >= 8):
                lines.append(f"Comic archive, {vision.comic_page_count(item.src)} pages (cover + sample pages shown)")
                pics.append(vision.contact_sheet(vision.comic_pages(item.src, 4), cols=4, cell=300))
            elif ext in IMAGE_EXT:
                img, info = vision.open_image(item.src, 1024)
                lines.append(f"Image {info.width}x{info.height} {info.fmt}"
                             + (f", camera {info.camera}" if info.camera else "")
                             + (f", taken {info.taken}" if info.taken else "")
                             + (f", animated {info.frames} frames" if info.animated else ""))
                pics.append(vision.contact_sheet(vision.gif_frames(item.src), 3) if info.animated else img)
            elif ext in VIDEO_EXT:
                v = vision.probe_video(item.src, samples=6)
                lines.append(f"Video {v.width}x{v.height}" + (f", {v.duration / 60:.1f} min" if v.duration else ""))
                if v.frames:
                    lines.append(f"Picture = {len(v.frames)} frames from across the video, in a grid")
                    pics.append(vision.contact_sheet(v.frames, cols=3, cell=320))
            elif ext == ".zip":
                with zipfile.ZipFile(item.src) as z:
                    names = z.namelist()
                lines.append(f"Zip with {len(names)} entries: " + ", ".join(names[:30]))
            elif ext in vision.TEXT_EXT or ext in DOC_TEXT_EXT:
                snip = vision.text_snippet(item.src)
                if snip:
                    lines.append("Content starts: " + snip.replace("\n", " ")[:1200])
        except Exception as e:
            lines.append(f"(couldn't read contents: {e})")
        return lines, [p for p in pics if p is not None]

    def folder_evidence(self, item: PlanItem, cancelled) -> tuple[list[str], list]:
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
        exts = Counter(os.path.splitext(p)[1].lower() or "(none)" for p, _ in files)
        rel = sorted(os.path.relpath(p, item.src) for p, _ in files)
        step = max(1, len(rel) // 40)
        lines = [f"FOLDER: {item.name}", f"{len(files)} files, {self._size(item.size)}",
                 "File types: " + ", ".join(f"{e} x{c}" for e, c in exts.most_common(12)),
                 "Sample of contents:\n" + "\n".join(rel[::step][:40])]
        notable = sorted(m for m in markers if m in {
            ".git", "package.json", "pyproject.toml", "setup.py", "cargo.toml", "go.mod", "makefile",
            "unins000.exe", "steam_api.dll", "steam_api64.dll"} or m.endswith(".sln"))
        if notable:
            lines.append("Notable files: " + ", ".join(notable))
        pics = []
        media = [p for p, _ in files if os.path.splitext(p)[1].lower() in IMAGE_EXT | VIDEO_EXT | COMIC_EXT]
        step = max(1, len(media) // 6)
        for p in media[::step][:6]:
            if cancelled():
                break
            e = os.path.splitext(p)[1].lower()
            try:
                if e in IMAGE_EXT:
                    pics.append(vision.open_image(p, 400)[0])
                elif e in VIDEO_EXT:
                    pics.extend(vision.probe_video(p, samples=2).frames)
                else:
                    pics.extend(vision.comic_pages(p, 1))
            except Exception:
                continue
        sheet = vision.contact_sheet(pics[:6], cols=3, cell=300)
        if sheet is not None:
            lines.append("Picture = samples of the media inside, in a grid")
        return lines, [sheet] if sheet is not None else []

    # ------------------------------------------------------------- the AI decides
    def decide(self, item: PlanItem, system: str, cancelled=lambda: False) -> None:
        lines, pics = self.folder_evidence(item, cancelled) if item.is_dir else self.file_evidence(item)
        if self.used:
            lines.append("Folders chosen so far: " + "; ".join(c for c, _ in self.used.most_common(40)))
        a = self.brain.ask(system, "\n".join(lines), SCHEMA, [vision.jpeg_b64(p) for p in pics])
        self.apply_answer(item, a)

    def apply_answer(self, item: PlanItem, a: dict) -> None:
        item.source = "ai"
        seen = str(a.get("seen", "")).strip()[:120]
        if a.get("leave"):
            item.include, item.category = False, "Left in place"
            item.reason = f"AI: {seen} - left in place"
            return
        top = a.get("main") if a.get("main") in TOPS else "Other"
        clean = lambda v, n: sanitize_folder_name(str(v or "").strip())[:n] if str(v or "").strip() else ""
        sub = clean(a.get("sub"), 40)
        tl = self.tag.lower()
        if sub.lower() == tl or sub.lower().endswith(" " + tl):
            sub = sub[: -len(self.tag)].strip()
        if not sub or sub.lower() == top.lower():
            sub = "Misc"
        series = "" if item.is_dir else clean(a.get("series"), 60)
        if top not in ("Videos", "Music", COMICS_TOP, "Books"):
            series = ""
        adult = ""
        if a.get("adult"):
            adult = {"hentai": "Hentai", "porn": "Adult", "gravure": "Gravure", "ecchi": "Ecchi"}.get(
                str(a.get("adult_type", "")).lower(), "Adult")
        item.adult = adult
        item.category = self.path(top, sub, adult, series)
        self.used[f"{top}/{sub}"] += 1
        item.reason = f"AI: {seen}" + (f" [{adult}]" if adult else "")

        stem, ext = (item.name, "") if item.is_dir else os.path.splitext(item.name)
        final_ext = ext
        if not item.is_dir and self.fix_ext and ext.lower() not in EXT_TO_CAT and ext.lower() not in COMIC_EXT:
            e = str(a.get("extension", "")).strip().lower()
            e = e if e.startswith(".") or not e else "." + e
            if 2 <= len(e) <= 6 and e[1:].isalnum() and e != ext.lower():
                if ext:           # unknown extension -> replace it
                    final_ext = e
                else:             # no extension -> the whole name is the stem
                    stem, final_ext = item.name, e
                item.new_name = stem + final_ext
        name = sanitize_file_name(str(a.get("name", "")).strip())[:80]
        if self.rename and a.get("rename") and name and name.lower() != stem.lower():
            item.new_name = name + ("" if item.is_dir else final_ext)

    # ------------------------------------------------------------- whole plan
    def run(self, plan: list[PlanItem], progress: Callable[[str, int], None] | None = None,
            cancelled: Callable[[], bool] = lambda: False) -> None:
        start = time.time()
        if not self.brain.model:
            if progress:
                progress("Loading the local AI model into GPU memory...", 0)
            self.brain.load()
        system = system_prompt(self.tag, self.sensitivity,
                               [("[folder] " if p.is_dir else "") + p.name for p in plan])
        failures = 0
        for i, item in enumerate(plan, 1):
            if cancelled():
                return
            if progress:
                progress(f"AI ({self.brain.model}) {i}/{len(plan)}: {item.name}", i)
            try:
                self.decide(item, system, cancelled)
            except BrainError as e:
                failures += 1
                if failures == i and failures >= 3:   # nothing works at all (Ollama stopped?) - give up
                    raise
                item.include, item.category, item.reason = False, "Not decided", f"AI failed: {e}"
                item.source = "ai"
            except Exception as e:
                item.include, item.category, item.reason = False, "Not decided", f"Couldn't read: {e}"
            if self.tag_names and item.adult and item.include:
                item.new_name = self.tagged_name(item)
        if progress:
            progress(f"AI sorted {len(plan)} items in {time.time() - start:.0f}s", len(plan))

import io
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import cv2  # noqa: F401
    import numpy as np
    import onnxruntime  # noqa: F401
    from PIL import Image, ImageDraw
    HAVE_LIBS = True
except ImportError:
    HAVE_LIBS = False

from spacefinder import organizer, sorter, vision  # noqa: E402


def photo(w, h, seed=0):
    """Photo-like image: smooth gradients + noise."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w]
    a = np.stack([(x / w * 200 + 30), (y / h * 180 + 40), ((x + y) / (w + h) * 160 + 60)], -1)
    a += rng.normal(0, 18, a.shape)
    return Image.fromarray(np.clip(a, 0, 255).astype("uint8"))


def cartoon(w, h):
    im = Image.new("RGB", (w, h), "#9fd7ff")
    d = ImageDraw.Draw(im)
    s = min(w, h)
    cx, cy = w // 2, h // 2
    d.ellipse((cx - s // 4, cy - s // 4, cx + s // 4, cy + s // 4), fill="#ffe0c8", outline="black", width=max(3, s // 80))
    d.ellipse((cx - s // 8, cy - s // 12, cx - s // 20, cy), fill="#3366ff", outline="black", width=3)
    d.ellipse((cx + s // 20, cy - s // 12, cx + s // 8, cy), fill="#3366ff", outline="black", width=3)
    d.polygon([(cx - s // 3, cy - s // 5), (cx, cy - s // 2), (cx + s // 3, cy - s // 5)], fill="#ff5fa0", outline="black")
    d.rectangle((0, h - h // 6, w, h), fill="#5bc35b")
    return im


def page(w=800, h=1200, gray=True, seed=0):
    im = photo(w, h, seed)
    return im.convert("L").convert("RGB") if gray else im


def save(img, path, **kw):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path, **kw)


def make_video(path, frames=40, size=(640, 360), seed=0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fourcc = cv2.VideoWriter_fourcc(*("MJPG" if path.endswith(".avi") else "mp4v"))
    vw = cv2.VideoWriter(path, fourcc, 10, size)
    for i in range(frames):
        im = np.array(photo(size[0], size[1], seed + i))[:, :, ::-1]
        vw.write(np.ascontiguousarray(im))
    vw.release()


def make_cbz(path, pages):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for i, p in enumerate(pages):
            b = io.BytesIO()
            p.save(b, "JPEG", quality=80)
            z.writestr(f"{i:03d}.jpg", b.getvalue())


@unittest.skipUnless(HAVE_LIBS, "needs onnxruntime, opencv, pillow, numpy")
class SorterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["APPDATA"] = tempfile.mkdtemp()
        cls.d = d = tempfile.mkdtemp()
        j = lambda *a: os.path.join(d, *a)
        save(photo(3840, 2160), j("a83f0c9e12d4b7aa.jpg"), quality=85)            # wallpaper, hash name
        save(cartoon(1920, 1080), j("anime_girl_wallpaper.png"))
        save(photo(1920, 1080, 3), j("Screenshot 2024-05-01.png"))
        ex = Image.Exif()
        ex[271], ex[272], ex[306] = "Canon", "EOS R6", "2023:07:04 18:30:12"
        save(photo(1200, 800, 4), j("IMG_4411.JPG"), exif=ex, quality=85)
        save(photo(900, 1200, 5), j("bikini_set_01.jpg"), quality=85)               # gravure by name
        with open(j("mystery"), "wb") as f:                                         # no extension, a JPEG
            b = io.BytesIO()
            photo(640, 480, 6).save(b, "JPEG")
            f.write(b.getvalue())
        make_video(j("Show.Name.S01E02.720p.avi"))
        make_video(j("[SubsPlease] Frieren - 05 (1080p) [ABCD1234].avi"))
        make_video(j("Some.Movie.2019.1080p.BluRay.x264.avi"))
        make_video(j("ABCD-123.avi"))                                               # adult product code
        make_video(j("VID_20230101_101010.avi"))
        make_video(j("Artist - Song (Official Music Video).avi"), frames=12)
        make_video(j("[Studio] hentai OVA - 02 [720p].avi"), frames=12)
        make_cbz(j("Batman 001.cbz"), [page(gray=False, seed=i) for i in range(10)])
        make_cbz(j("Some Story vol 3.cbz"), [page(gray=True, seed=i) for i in range(10)])
        make_cbz(j("[Artist] hentai doujin.cbz"), [page(gray=True, seed=i) for i in range(10)])
        make_cbz(j("Tower Webtoon ch 12.cbz"), [page(700, 2600, gray=False, seed=i) for i in range(6)])
        with open(j("invoice_2024.pdf"), "wb") as f:
            f.write(b"%PDF-1.4\n%%EOF")
        with open(j("notes.txt"), "w") as f:
            f.write("hello")
        # folders
        for e in (1, 2, 3):
            make_video(j("New folder", f"Cool.Show.S02E0{e}.avi"), frames=12, seed=e)
        for i in range(10):
            save(page(gray=True, seed=i), j("ch12", f"{i:03d}.jpg"), quality=80)
        for i in range(4):
            save(photo(2560, 1440, i), j("asdf", f"w{i}.jpg"), quality=80)
        os.makedirs(j("myproject", ".git"))
        with open(j("myproject", "main.py"), "w") as f:
            f.write("print(1)")
        os.makedirs(j("Pictures"))   # library folder - must not be moved

        cls.plan = organizer.build_plan(d, include_folders=True)
        sorter.DeepSorter(rename_meaningless=True).run(cls.plan)
        cls.by = {p.name: p for p in cls.plan}

    def cat(self, name):
        return self.by[name].category

    def test_model_loads_and_reads_photos_as_neutral(self):
        m = vision.VisionModel()
        p = m.classify(photo(640, 480, 9))
        self.assertGreater(p.neutral + p.drawings, 0.5)
        self.assertLess(p.explicit, 0.5)

    def test_pictures(self):
        self.assertEqual(self.cat("a83f0c9e12d4b7aa.jpg"), "Pictures/Wallpapers")
        self.assertEqual(self.by["a83f0c9e12d4b7aa.jpg"].new_name, "Wallpaper 3840x2160.jpg")
        self.assertEqual(self.cat("anime_girl_wallpaper.png"), "Pictures/Anime Wallpapers")
        self.assertEqual(self.cat("Screenshot 2024-05-01.png"), "Pictures/Screenshots")
        self.assertEqual(self.cat("IMG_4411.JPG"), "Pictures/Camera Photos")
        self.assertEqual(self.cat("bikini_set_01.jpg"), "Pictures/Photos 18p")

    def test_unknown_file_gets_extension(self):
        self.assertEqual(self.by["mystery"].new_name, "mystery.jpg")
        self.assertTrue(self.cat("mystery").startswith("Pictures/"))

    def test_videos(self):
        self.assertEqual(self.cat("Show.Name.S01E02.720p.avi"), "Videos/TV Shows/Show Name")
        self.assertEqual(self.cat("[SubsPlease] Frieren - 05 (1080p) [ABCD1234].avi"), "Videos/Anime/Frieren")
        self.assertEqual(self.cat("Some.Movie.2019.1080p.BluRay.x264.avi"), "Videos/Movies")
        self.assertEqual(self.by["Some.Movie.2019.1080p.BluRay.x264.avi"].new_name, "Some Movie (2019).avi")
        self.assertEqual(self.cat("ABCD-123.avi"), "Videos/Clips 18p")
        self.assertEqual(self.cat("VID_20230101_101010.avi"), "Videos/Camera Videos")
        self.assertEqual(self.cat("Artist - Song (Official Music Video).avi"), "Videos/Music Videos")
        self.assertEqual(self.cat("[Studio] hentai OVA - 02 [720p].avi"), "Videos/Anime 18p/hentai OVA")

    def test_comics(self):
        self.assertEqual(self.cat("Batman 001.cbz"), "Comics & Manga/Comics")
        self.assertEqual(self.cat("Some Story vol 3.cbz"), "Comics & Manga/Manga")
        self.assertEqual(self.cat("[Artist] hentai doujin.cbz"), "Comics & Manga/Manga 18p")
        self.assertEqual(self.cat("Tower Webtoon ch 12.cbz"), "Comics & Manga/Webtoons")

    def test_documents(self):
        self.assertEqual(self.cat("invoice_2024.pdf"), "Documents/Invoices & Receipts")
        self.assertEqual(self.cat("notes.txt"), "Documents/Word & Text")

    def test_folders(self):
        self.assertEqual(self.cat("New folder"), "Videos/TV Shows")
        self.assertEqual(self.by["New folder"].new_name, "Cool Show")
        self.assertEqual(self.cat("ch12"), "Comics & Manga/Manga")
        self.assertEqual(self.cat("asdf"), "Pictures/Wallpapers")
        self.assertEqual(self.by["asdf"].new_name, "Wallpaper Pack (4)")
        self.assertFalse(self.by["myproject"].include)
        self.assertNotIn("Pictures", self.by)

    def test_apply_and_undo_nested(self):
        d = tempfile.mkdtemp()
        make_video(os.path.join(d, "Show.Name.S01E01.avi"), frames=10)
        os.makedirs(os.path.join(d, "New folder"))
        for e in (1, 2):
            make_video(os.path.join(d, "New folder", f"X.S01E0{e}.avi"), frames=10)
        plan = organizer.build_plan(d, include_folders=True)
        sorter.DeepSorter().run(plan)
        moved, errors, log = organizer.apply_plan(d, plan)
        self.assertEqual((moved, errors), (2, []))
        self.assertTrue(os.path.exists(os.path.join(d, "Videos", "TV Shows", "Show Name", "Show.Name.S01E01.avi")))
        self.assertTrue(os.path.isdir(os.path.join(d, "Videos", "TV Shows", "X")))
        organizer.undo(log)
        self.assertEqual(sorted(os.listdir(d)), ["New folder", "Show.Name.S01E01.avi"])


class AdultLogicTests(unittest.TestCase):
    """Decision rules on model scores (no model needed)."""

    def setUp(self):
        self.s = sorter.DeepSorter(use_vision=False)

    def test_thresholds(self):
        P = vision.Probs
        self.assertEqual(self.s.adult_from_probs(P(0.1, 0.7, 0.1, 0.05, 0.05)), "Hentai")
        self.assertEqual(self.s.adult_from_probs(P(0.0, 0.1, 0.1, 0.75, 0.05)), "Adult")
        self.assertEqual(self.s.adult_from_probs(P(0.0, 0.0, 0.2, 0.05, 0.75)), "Gravure")
        self.assertEqual(self.s.adult_from_probs(P(0.8, 0.1, 0.1, 0.0, 0.0)), "")
        self.assertEqual(self.s.adult_from_probs(P(0.0, 0.0, 0.95, 0.03, 0.02)), "")

    def test_video_needs_several_frames(self):
        P = vision.Probs
        safe = [P(0, 0, 0.95, 0.03, 0.02)] * 7
        one_bad = safe + [P(0, 0.05, 0.1, 0.8, 0.05)]
        self.assertEqual(self.s.aggregate(one_bad)[0], "")       # a single odd frame isn't enough
        many_bad = [P(0, 0.05, 0.1, 0.8, 0.05)] * 4 + safe[:4]
        self.assertEqual(self.s.aggregate(many_bad)[0], "Adult")

    def test_tag_and_root(self):
        self.assertEqual(self.s.path("Pictures", "Wallpapers", "Hentai"), "Pictures/Wallpapers 18p")
        self.assertEqual(self.s.path("Videos", "Anime", "Hentai", "Show"), "Videos/Anime 18p/Show")
        self.assertEqual(self.s.path("Videos", "Anime"), "Videos/Anime")
        top = sorter.DeepSorter(use_vision=False, place="top")
        self.assertEqual(top.path("Videos", "Music Videos", "Adult"), "Videos 18p/Music Videos")
        root = sorter.DeepSorter(use_vision=False, tag="18+", place="root")
        self.assertEqual(root.path("Videos", "Movies", "Adult"), "18+/Videos/Movies")

    def test_tag_names(self):
        s = sorter.DeepSorter(use_vision=False, tag_names=True)
        mk = lambda n, d=False, new="": organizer.PlanItem("x/" + n, n, 1, "Other", is_dir=d, new_name=new)
        self.assertEqual(s.tagged_name(mk("clip.mp4")), "clip 18p.mp4")
        self.assertEqual(s.tagged_name(mk("a83f.jpg", new="Wallpaper 3840x2160.jpg")), "Wallpaper 3840x2160 18p.jpg")
        self.assertEqual(s.tagged_name(mk("My Set", d=True)), "My Set 18p")
        self.assertEqual(s.tagged_name(mk("clip 18p.mp4")), "")          # already tagged: keep name
        d = tempfile.mkdtemp()
        open(os.path.join(d, "ABCD-123.mp4"), "wb").close()
        open(os.path.join(d, "holiday.mp4"), "wb").close()
        plan = organizer.build_plan(d)
        s.run(plan)
        names = {p.name: p.new_name for p in plan}
        self.assertEqual(names, {"ABCD-123.mp4": "ABCD-123 18p.mp4", "holiday.mp4": ""})

    def test_names(self):
        self.assertEqual(self.s.adult_from_name("SSIS-123", video=True), "Adult")
        self.assertEqual(self.s.adult_from_name("IMG-1234", video=True), "")
        self.assertEqual(self.s.adult_from_name("family vacation"), "")
        self.assertTrue(sorter.is_meaningless("New folder (3)"))
        self.assertFalse(sorter.is_meaningless("Holiday 2023"))


if __name__ == "__main__":
    unittest.main()

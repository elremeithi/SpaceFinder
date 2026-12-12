"""AI organizer tests against a fake Ollama server on 127.0.0.1 (no real model needed)."""
import base64
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import cv2
    import numpy as np
    from PIL import Image
    HAVE_LIBS = True
except ImportError:
    HAVE_LIBS = False

from spacefinder import brain, organizer, sorter  # noqa: E402

# What the fake model answers, by item name: (main, sub, series, adult_type, name, rename, extension, leave)
ANSWERS = {
    "a83f0c9e12d4b7aa.jpg": ("Pictures", "Wallpapers", "", "none", "Mountain lake at dawn", True, "", False),
    "anime_wall.png": ("Pictures", "Anime Wallpapers", "", "hentai", "Anime girl", False, "", False),
    "mystery": ("Pictures", "Photos", "", "none", "Beach", False, ".jpg", False),
    "Show.Name.S01E02.avi": ("Videos", "TV Shows", "Show Name", "none", "Show Name S01E02", False, "", False),
    "ABCD-123.avi": ("Videos", "Clips", "", "porn", "Clip", False, "", False),
    "Some Story vol 3.cbz": ("Comics & Manga", "Manga", "Some Story", "none", "Some Story Vol 3", False, "", False),
    "doujin.cbz": ("Comics & Manga", "Manga 18p", "", "hentai", "Doujin", False, "", False),
    "notes.txt": ("Documents", "Notes", "Some Story", "none", "Shopping notes", False, "", False),
    "New folder": ("Videos", "TV Shows", "", "none", "Cool Show", True, "", False),
    "myproject": ("Code", "Projects", "", "none", "myproject", False, "", True),
}


class FakeOllama(BaseHTTPRequestHandler):
    vram = 6_000_000_000
    chats: list = []

    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/api/tags":
            self._send({"models": [{"name": "llama3.2:3b"}, {"name": "qwen3.5:9b"}]})
        elif self.path == "/api/ps":
            self._send({"models": [{"name": "qwen3.5:9b", "model": "qwen3.5:9b", "size": 6_000_000_000,
                                    "size_vram": self.vram}]})
        else:
            self._send({}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        if self.path == "/api/show":
            caps = ["completion", "vision"] if body["model"].startswith("qwen") else ["completion"]
            self._send({"capabilities": caps})
        elif self.path == "/api/generate":
            self._send({"done": True})
        elif self.path == "/api/chat":
            FakeOllama.chats.append(body)
            text = body["messages"][-1]["content"]
            first = text.splitlines()[0].split(": ", 1)[1]
            m, s, se, at, n, rn, ext, lv = ANSWERS.get(first, ("Other", "Misc", "", "none", "", False, "", False))
            ans = {"seen": f"looks like {first}", "main": m, "sub": s, "series": se, "adult": at != "none",
                   "adult_type": at, "name": n, "rename": rn, "extension": ext, "leave": lv}
            self._send({"message": {"role": "assistant", "content": json.dumps(ans)}})
        else:
            self._send({}, 404)


def start_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def img(w, h, seed=0):
    rng = np.random.default_rng(seed)
    return Image.fromarray(rng.integers(0, 255, (h, w, 3), dtype=np.uint8))


def make_video(path, frames=30, size=(320, 180)):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 10, size)
    for i in range(frames):
        vw.write(np.ascontiguousarray(np.array(img(*size, i))[:, :, ::-1]))
    vw.release()


def make_cbz(path, n=10):
    with zipfile.ZipFile(path, "w") as z:
        for i in range(n):
            b = io.BytesIO()
            img(300, 450, i).save(b, "JPEG")
            z.writestr(f"{i:03d}.jpg", b.getvalue())


class HostTests(unittest.TestCase):
    def test_only_local_hosts(self):
        for bad in ("http://example.com:11434", "http://8.8.8.8:11434", "https://api.ollama.com"):
            with self.assertRaises(brain.BrainError):
                brain.check_host(bad)
        self.assertEqual(brain.check_host("127.0.0.1"), "http://127.0.0.1:11434")
        self.assertEqual(brain.check_host("http://192.168.1.20:11434/"), "http://192.168.1.20:11434")
        self.assertEqual(brain.check_host("http://localhost:8080"), "http://localhost:8080")

    def test_ollama_not_running(self):
        b = brain.OllamaBrain(host="http://127.0.0.1:9")
        with self.assertRaises(brain.BrainError):
            b.load()


@unittest.skipUnless(HAVE_LIBS, "needs opencv, pillow, numpy")
class AISorterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["APPDATA"] = tempfile.mkdtemp()
        cls.srv, cls.host = start_server()
        cls.d = d = tempfile.mkdtemp()
        j = lambda *a: os.path.join(d, *a)
        img(1920, 1080).save(j("a83f0c9e12d4b7aa.jpg"))
        img(800, 600, 1).save(j("anime_wall.png"))
        b = io.BytesIO()
        img(640, 480, 2).save(b, "JPEG")
        open(j("mystery"), "wb").write(b.getvalue())
        make_video(j("Show.Name.S01E02.avi"))
        make_video(j("ABCD-123.avi"))
        make_cbz(j("Some Story vol 3.cbz"))
        make_cbz(j("doujin.cbz"))
        open(j("notes.txt"), "w").write("milk, eggs, bread")
        open(j("weird.bin"), "wb").write(os.urandom(300))
        for e in (1, 2):
            make_video(j("New folder", f"Cool.Show.S02E0{e}.avi"), frames=12)
        os.makedirs(j("myproject", ".git"))
        open(j("myproject", "main.py"), "w").write("print(1)")
        FakeOllama.chats.clear()
        cls.plan = organizer.build_plan(d, include_folders=True)
        cls.ai = sorter.AISorter(brain.OllamaBrain(host=cls.host), rename_meaningless=True)
        cls.ai.run(cls.plan)
        cls.by = {p.name: p for p in cls.plan}
        cls.first_run = list(FakeOllama.chats)
        cls.req = {json.loads(json.dumps(c))["messages"][-1]["content"].splitlines()[0].split(": ", 1)[1]: c
                   for c in cls.first_run}

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_model_on_gpu(self):
        self.assertEqual(self.ai.brain.model, "qwen3.5:9b")     # qwen3.5 preferred over others
        self.assertTrue(self.ai.brain.vision)
        self.assertIn("on GPU", self.ai.model_status)

    def test_every_item_decided_by_ai(self):
        self.assertEqual(len(self.first_run), len(self.plan))
        for c in self.first_run:
            self.assertEqual(c["model"], "qwen3.5:9b")
            self.assertIs(c["think"], False)
            self.assertEqual(c["format"]["required"], sorter.SCHEMA["required"])
        self.assertTrue(all(p.source == "ai" and p.reason.startswith("AI:") for p in self.plan))

    def test_model_sees_the_content(self):
        for name in ("a83f0c9e12d4b7aa.jpg", "mystery", "Show.Name.S01E02.avi", "doujin.cbz", "New folder"):
            images = self.req[name]["messages"][-1].get("images", [])
            self.assertEqual(len(images), 1, name)
            Image.open(io.BytesIO(base64.b64decode(images[0]))).verify()
        self.assertIn("frames from across the video", self.req["Show.Name.S01E02.avi"]["messages"][-1]["content"])
        self.assertIn("milk, eggs", self.req["notes.txt"]["messages"][-1]["content"])
        self.assertIn("file header says: .jpg", self.req["mystery"]["messages"][-1]["content"])
        self.assertIn("Cool.Show.S02E01.avi", self.req["New folder"]["messages"][-1]["content"])
        self.assertIn("Notable files: .git", self.req["myproject"]["messages"][-1]["content"])

    def test_destinations(self):
        c = lambda n: self.by[n].category
        self.assertEqual(c("a83f0c9e12d4b7aa.jpg"), "Pictures/Wallpapers")
        self.assertEqual(c("anime_wall.png"), "Pictures/Anime Wallpapers 18p")
        self.assertEqual(c("Show.Name.S01E02.avi"), "Videos/TV Shows/Show Name")
        self.assertEqual(c("ABCD-123.avi"), "Videos/Clips 18p")
        self.assertEqual(c("Some Story vol 3.cbz"), "Comics & Manga/Manga/Some Story")
        self.assertEqual(c("doujin.cbz"), "Comics & Manga/Manga 18p")      # "Manga 18p" from AI not doubled
        self.assertEqual(c("notes.txt"), "Documents/Notes")                 # no series outside media
        self.assertEqual(c("weird.bin"), "Other/Misc")
        self.assertEqual(c("New folder"), "Videos/TV Shows")
        self.assertFalse(self.by["myproject"].include)
        self.assertEqual(self.by["anime_wall.png"].adult, "Hentai")
        self.assertEqual(self.by["ABCD-123.avi"].adult, "Adult")

    def test_names(self):
        n = lambda k: self.by[k].new_name
        self.assertEqual(n("a83f0c9e12d4b7aa.jpg"), "Mountain lake at dawn.jpg")
        self.assertEqual(n("mystery"), "mystery.jpg")
        self.assertEqual(n("New folder"), "Cool Show")
        self.assertEqual(n("anime_wall.png"), "")                            # AI said keep the name

    def test_apply_and_undo(self):
        plan = self._copy_plan()
        moved, errors, log = organizer.apply_plan(self.d2, plan)
        self.assertEqual(errors, [])
        self.assertTrue(os.path.exists(os.path.join(self.d2, "Videos", "TV Shows", "Cool Show", "Cool.Show.S02E01.avi")))
        self.assertTrue(os.path.exists(os.path.join(self.d2, "Pictures", "Anime Wallpapers 18p", "anime_wall 18p.png")))
        organizer.undo(log)
        self.assertIn("New folder", os.listdir(self.d2))
        self.assertIn("anime_wall.png", os.listdir(self.d2))

    def _copy_plan(self):
        import shutil
        self.d2 = tempfile.mkdtemp()
        shutil.copytree(self.d, self.d2, dirs_exist_ok=True)
        plan = organizer.build_plan(self.d2, include_folders=True)
        s = sorter.AISorter(brain.OllamaBrain(host=self.host), rename_meaningless=True, tag_names=True)
        s.run(plan)
        return plan

    def test_cpu_only_is_refused(self):
        FakeOllama.vram = 0
        try:
            with self.assertRaises(brain.BrainError) as cm:
                brain.OllamaBrain(host=self.host).load()
            self.assertIn("CPU", str(cm.exception))
        finally:
            FakeOllama.vram = 6_000_000_000


@unittest.skipUnless(HAVE_LIBS, "needs opencv, pillow, numpy")
class PreviewTests(unittest.TestCase):
    def test_preview_kinds(self):
        from spacefinder import preview
        d = tempfile.mkdtemp()
        j = lambda *a: os.path.join(d, *a)
        make_video(j("v.avi"), frames=40)
        img(800, 600).save(j("p.jpg"))
        open(j("t.txt"), "w").write("hello preview")
        make_cbz(j("c.cbz"))
        os.makedirs(j("f"))
        img(100, 100).save(j("f", "x.png"))
        v = preview.load(j("v.avi"))
        self.assertEqual((v.kind, len(v.frames), len(v.labels)), ("video", 8, 8))
        self.assertIn("paused, muted", v.info)
        self.assertEqual(preview.load(j("p.jpg")).kind, "image")
        self.assertEqual(preview.load(j("t.txt")).text, "hello preview")
        self.assertEqual(preview.load(j("c.cbz")).kind, "comic")
        f = preview.load(j("f"))
        self.assertEqual((f.kind, len(f.frames)), ("folder", 1))
        self.assertIn("x.png", f.text)
        self.assertEqual(preview.load(j("gone.mp4")).kind, "missing")


class PathTests(unittest.TestCase):
    def setUp(self):
        self.s = sorter.AISorter(brain.OllamaBrain())

    def test_tag_and_root(self):
        self.assertEqual(self.s.path("Pictures", "Wallpapers", "Hentai"), "Pictures/Wallpapers 18p")
        self.assertEqual(self.s.path("Videos", "Anime", "Hentai", "Show"), "Videos/Anime 18p/Show")
        self.assertEqual(self.s.path("Videos", "Anime"), "Videos/Anime")
        top = sorter.AISorter(brain.OllamaBrain(), place="top")
        self.assertEqual(top.path("Videos", "Music Videos", "Adult"), "Videos 18p/Music Videos")
        root = sorter.AISorter(brain.OllamaBrain(), tag="18+", place="root")
        self.assertEqual(root.path("Videos", "Movies", "Adult"), "18+/Videos/Movies")

    def test_tagged_name(self):
        mk = lambda n, d=False, new="": organizer.PlanItem("x/" + n, n, 1, "Other", is_dir=d, new_name=new)
        self.assertEqual(self.s.tagged_name(mk("clip.mp4")), "clip 18p.mp4")
        self.assertEqual(self.s.tagged_name(mk("a.jpg", new="Lake.jpg")), "Lake 18p.jpg")
        self.assertEqual(self.s.tagged_name(mk("My Set", d=True)), "My Set 18p")
        self.assertEqual(self.s.tagged_name(mk("clip 18p.mp4")), "")


if __name__ == "__main__":
    unittest.main()

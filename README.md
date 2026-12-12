# Space Finder

**Space Finder** is a Windows app that frees up disk space and tidies up clutter. It runs **100% offline**: no internet, no cloud, no accounts, and no data ever leaves the PC.

| Tab | What it does |
|---|---|
| **Dashboard** | Shows free space on each drive, with one-click Quick Clean |
| **Junk & Corrupt Finder** | Finds empty files and folders, unfinished downloads (`.crdownload`, `.part`...), corrupt or truncated files (JPG, PNG, PDF, ZIP, DOCX/XLSX/PPTX, MP4, MP3...), zero-filled broken copies, Office lock files (`~$...`), broken shortcuts and Thumbs.db |
| **File Organizer** | **AI sort:** your local AI model (e.g. Qwen 3.5 on your GPU) looks *inside* pictures, videos, comics and documents, then sorts everything into `Category / Sub-category` folders. Adult content is tagged (default tag `18p`). It also identifies unknown files and folders and suggests names. Preview first, **Undo** afterwards |
| **Duplicates** | Finds byte-identical copies and keeps the "original" automatically (one copy is always kept) |
| **System Cleaner** | Cleans user and Windows Temp, the Windows Update cache, Delivery Optimization, crash dumps and WER reports, the thumbnail cache, browser caches (Chrome, Edge, Brave, Firefox), shader caches, and optionally old logs, Prefetch and Windows.old. Also empties the **Recycle Bin** |

## The AI: your own model on your own GPU
The File Organizer is sorted **100% by a local vision-language model**, for example **Qwen 3.5**, served by [Ollama](https://ollama.com) on your graphics card. There are no hand-written sorting rules and no CPU classifier. If the model isn't available, nothing is sorted.

**One-time setup:**
1. Install Ollama.
2. Install a model:
   ```
   ollama pull qwen3.5
   ```
   Any vision model works. `qwen3.5` is picked automatically when it is installed.
3. In the **File Organizer**, click **Detect / load on GPU**. The status line shows, for example, `qwen3.5:9b on GPU`.

**How each item is judged:**
* For every file, Space Finder gives the model:
  * the picture itself (images)
  * a grid of 6 frames from across the video (videos)
  * the cover and sample pages (comics)
  * the start of the text (documents)
  * the file header (unknown files)
  * the name, size, EXIF and duration
* For every folder, it gives a listing plus sample pictures from inside.
* The model answers with the main folder, sub-folder, series or show name, whether to tag it `18p`, a suggested name, the correct extension, and whether to leave it in place (code projects, installed programs).

**Privacy and GPU:**
* Space Finder only talks to Ollama on this PC (`127.0.0.1`) or a private home-network address. It refuses internet hosts and bypasses proxies.
* If Ollama loads the model on the CPU instead of the GPU, Space Finder stops and tells you. Update the GPU driver, or pick a smaller model that fits in video memory.

**Junk Finder review:** uses built-in safety rules. Optionally, the local model gives a second opinion (**Settings**). The model can never upgrade a "Review/Keep" verdict to "Delete".

## Deep AI sort (File Organizer)
Anything flagged gets a **twin folder right next to the normal one**, marked with your tag (default `18p`). The tag is only a marker for finding and deleting those files later.

| Item | Normal folder | Flagged twin |
|---|---|---|
| Wallpapers | `Pictures/Wallpapers`, `Pictures/Anime Wallpapers` | `Pictures/Wallpapers 18p`, `Pictures/Anime Wallpapers 18p` |
| Photos, gravure / swimsuit sets | `Pictures/Photos` | `Pictures/Photos 18p` |
| Anime episodes | `Videos/Anime/<Series>` | `Videos/Anime 18p/<Series>` |
| TV episodes | `Videos/TV Shows/<Show>` | `Videos/TV Shows 18p/<Show>` |
| Movies / clips / music videos | `Videos/Movies`, `Videos/Clips`, `Videos/Music Videos` | `Videos/Movies 18p`, `Videos/Clips 18p`, `Videos/Music Videos 18p` |
| Comics (color) / manga (B&W) / webtoons | `Comics & Manga/Comics`, `.../Manga`, `.../Webtoons` | `Comics & Manga/Comics 18p`, `.../Manga 18p`, `.../Webtoons 18p` |
| Screenshots, camera photos, GIFs, art, documents by topic | `Pictures/Screenshots`, `Pictures/Camera Photos`, `Documents/Invoices & Receipts`... | |

* **Put tagged folders:**
  * next to each folder (`Anime` + `Anime 18p`, the default)
  * next to each main folder (`Videos` + `Videos 18p/Anime`)
  * all in one `18p` folder
* **Add tag to file names:** `clip.mp4` → `clip 18p.mp4`, so Windows search finds them too.
* **Removing them later:**
  * In the organizer preview, **Delete tagged items** deletes every flagged item at once (Recycle Bin or permanently).
  * In **Junk & Corrupt Finder**, tick **18p folders** to find every tagged folder in the folders you scan and delete them in one go.
* **Unknown files:** files with no extension are identified by the AI from their contents and get the right extension.
* **Unknown folders:** the AI looks at each sub-folder as a whole, files it in the right place and suggests a name (e.g. `New folder (3)` → the show name).
* **Left in place:** code projects and installed programs are not moved.
* **Optional rename:** the AI suggests descriptive names for meaningless or messy ones (`a83f0c9e.jpg` → `Sunset over lake.jpg`).
* **Tag:** editable (`18p` by default).
* **Sensitivity:** Strict, Balanced or Relaxed. This changes the instruction the AI gets.
* **Accuracy:** no classifier is perfect. Check the preview: the *Why* column shows what the AI saw (for example `AI: anime girl in swimsuit on beach [Ecchi]`). Use **Change folder...** and **Rename...** to fix anything before clicking Organize.

## Right-click on any file
In the Organizer, Junk Finder and Duplicates lists, right-click a file or folder to:
* **Preview** it in a popup:
  * pictures
  * videos as 8 still frames from across the video (paused, no sound)
  * comic pages
  * text
  * a folder's contents with sample pictures

  Use ← → to step through frames or pages. Enter also opens the preview.
* **Open** it with its normal program.
* **Find file** to show it selected in Explorer.
* **Copy path**.

## Safety
* Your own files go to the **Recycle Bin** by default, so they can be restored. System junk (temp files and caches) is deleted permanently.
* Windows, Program Files, ProgramData, AppData and drive roots are protected in the user-file scanners.
* Files that are in use are skipped, and every delete asks for confirmation.
* Unfinished downloads less than 24 hours old are ignored, because they may still be downloading.

## Run it
**Option A (with Python 3.10+ installed):** double-click `Run_SpaceFinder.bat`, or run:
```
python main.py
```
**Option B (no Python):** download `SpaceFinder-<version>.exe` from the [Releases page](https://github.com/elremeithi/SpaceFinder/releases) (each version has its own release; changes are in `CHANGELOG.md`), or on any PC with Python, run `build_exe.bat` once. Then copy `dist\SpaceFinder.exe` to the offline PC with a USB stick. It is a single file, needs no install, and asks for Administrator rights so it can clean the Windows locations.

## Tests
```
python -m unittest discover tests
```

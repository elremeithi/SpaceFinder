# Space Finder

**Space Finder** is a Windows app that frees up disk space and tidies up clutter. It runs **100% offline**: no internet, no cloud, no accounts, and no data ever leaves the PC.

| Tab | What it does |
|---|---|
| **Dashboard** | Shows free space on each drive, with one-click Quick Clean |
| **Junk & Corrupt Finder** | Finds empty files and folders, unfinished downloads (`.crdownload`, `.part`...), corrupt or truncated files (JPG, PNG, PDF, ZIP, DOCX/XLSX/PPTX, MP4, MP3...), zero-filled broken copies, Office lock files (`~$...`), broken shortcuts and Thumbs.db |
| **File Organizer** | **Deep AI sort:** a local AI vision model looks *inside* pictures, videos and comics, then sorts everything into `Category / Sub-category` folders. Adult content is tagged (default tag `18+`). It also identifies unknown files and folders and suggests names. Preview first, **Undo** afterwards |
| **Duplicates** | Finds byte-identical copies and keeps the "original" automatically (one copy is always kept) |
| **System Cleaner** | Cleans user and Windows Temp, the Windows Update cache, Delivery Optimization, crash dumps and WER reports, the thumbnail cache, browser caches (Chrome, Edge, Brave, Firefox), shader caches, and optionally old logs, Prefetch and Windows.old. Also empties the **Recycle Bin** |

## The offline "AI" (Smart Engine for junk review & quick sort)
There are two engines, and both run on the PC itself:

1. **Built-in Smart Engine** (the default). It needs no setup and is instant.
   * **Junk review:** gives every finding a verdict of **Delete**, **Review** or **Keep**, with a reason.
     * Files modified recently, and names that look important (`thesis`, `tax`, `passport`, `wedding`, `backup`...), are sent to Review.
     * Folders that look like app or project structure (`src`, `assets`, `saves`...) are kept.
     * Only items it is sure about are pre-selected for deletion.
   * **Smart organizing:** goes beyond file types.
     * It spots *Screenshots*, *Camera Photos*, *WhatsApp Media*, *Invoices & Receipts*, *Finance*, *School*, *Career*, *Installers* and *Wallpapers* from file-name patterns.
     * Related files are grouped into project folders. For example, `Acme_report.docx`, `Acme_budget.xlsx` and `Acme_pitch.pptx` go into **Project - Acme**.
     * It reuses folders that already exist (for example, images go into an existing `Pictures` folder).
2. **Local LLM (optional)**. If [Ollama](https://ollama.com) is installed on the PC with a model in it (for example `ollama pull llama3.2:3b`), choose it in **Settings**.
   * It talks only to `127.0.0.1` and refuses any other host. It also bypasses proxies, so nothing can leave the machine.
   * The LLM can never upgrade a built-in "Review/Keep" verdict to "Delete".

## Deep AI sort (File Organizer)
A small neural network ships inside the app (`spacefinder/models/nsfw_mobilenet.onnx`, MobileNetV2, MIT licence, about 92% accurate). It runs on the CPU with ONNX Runtime and needs no internet, GPU or API key. A few thousand files usually take a few minutes. It sorts every picture, video frame and comic page into *drawings*, *hentai*, *neutral*, *porn* or *sexy*. Filename intelligence then adds the details: TV episode and anime release patterns, movie year and quality tags, EXIF camera data, image size and shape, and black & white vs color pages.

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
* **Unknown files:** files with no extension are identified from their contents (JPEG, MP4, PDF, ZIP, CBZ, text...) and get the right extension.
* **Unknown folders:** each sub-folder is analysed as a whole and filed in the right place. Generic names get a suggested replacement:
  * TV season → show name
  * photo album → `Photos 2023-07-04 to 2023-07-09`
  * wallpaper dump → `Wallpaper Pack (54)`
  * manga chapter → `Comics & Manga/Manga`
* **Left in place:** code projects and empty folders are not moved.
* **Optional rename:** meaningless and messy names can be renamed: hash names (`a83f0c9e.jpg` → `Wallpaper 3840x2160.jpg`), `New folder (3)`, and scene-style movie names (`Movie.2019.1080p...` → `Movie (2019).mkv`).
* **Tag:** editable (`18p` by default).
* **Sensitivity:** set it to Strict, Balanced or Relaxed. Videos need several flagged frames and comics several flagged pages, so a single odd frame doesn't trigger the tag.
* **Accuracy:** no classifier is perfect. Check the preview: the *Why* column shows what the AI saw (for example `AI: hentai 92%`). Use **Change folder...** and **Rename...** to fix anything before clicking Organize.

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
**Option B (offline PC without Python):** on any PC with Python, run `build_exe.bat` once. Then copy `dist\SpaceFinder.exe` to the offline PC with a USB stick. It is a single file, needs no install, and asks for Administrator rights so it can clean the Windows locations.

## Tests
```
python -m unittest discover tests
```

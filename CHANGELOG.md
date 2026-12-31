# Changelog

## 1.3.0
- Refresh drive usage from the dashboard and see a low-space warning at 90% usage.
- Use clearer quick actions, updated navigation and a navy and teal theme across all six tabs.
- Reach more controls at high zoom with scrolling, compact tabs and grouped scan options.
- Review a clearer permanent deletion warning in System Cleaner.

## 1.2.0
- Right-click any file or folder in the Organizer, Junk Finder and Duplicates lists:
  - **Preview**, **Open file**, **Find file** (show it in Explorer) and **Copy path**.
- Preview popup:
  - It is half the size of the main window.
  - It shows the picture, paused and muted still frames from across a video, comic pages, text, or a folder's contents with sample pictures.
  - ← → steps through the frames or pages.
- The version number is shown in the window title and in the exe's Properties. Each version gets its own release.

## 1.1.0
- The File Organizer is sorted 100% by your local AI model (e.g. Qwen 3.5) running on the GPU through Ollama.
  - For each item, the model sees the picture, video frames, comic pages, text or the folder's contents.
  - It decides the folder, the 18p tag, the name and the extension.
- The built-in CPU classifier and the rule-based sorting were removed. Space Finder refuses to sort if the model runs on the CPU.
- The Ollama server may be on this PC or a home-network address only.
- The exe is smaller (78 MB). A zip download is also published.

## 1.0.0
- First release:
  - Junk & Corrupt Finder
  - File Organizer with twin `18p` folders and the option to add the tag to file names
  - Duplicates finder
  - System Cleaner (temp files, caches, Recycle Bin)
  - Interface size setting

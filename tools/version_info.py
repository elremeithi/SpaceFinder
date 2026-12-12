"""Writes the Windows version resource for PyInstaller (shown in the exe's Properties > Details)."""
import os
import re
import sys

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ver = re.search(r'__version__\s*=\s*"([^"]+)"', open(os.path.join(root, "spacefinder", "__init__.py")).read()).group(1)
nums = tuple(int(x) for x in (ver.split(".") + ["0"] * 4)[:4])
out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "version_info.txt")
open(out, "w", encoding="utf-8").write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Space Finder'),
      StringStruct('FileDescription', 'Space Finder - offline disk cleaner & AI organizer'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', 'SpaceFinder'),
      StringStruct('OriginalFilename', 'SpaceFinder.exe'),
      StringStruct('ProductName', 'Space Finder'),
      StringStruct('ProductVersion', '{ver}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""")
print(ver)

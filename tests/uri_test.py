import os
import sys
from pathlib import Path

base = Path(r"C:\Users\98284\.astrbot\data\plugin_data\astrbot_plugin_jmcomic_downloader")
img = None
for root, dirs, files in os.walk(base):
    for f in files:
        if Path(f).suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp', '.gif'):
            img = Path(root) / f
            break
    if img:
        break

if not img:
    print("NO_IMG_FOUND")
    sys.exit(0)

p = img.resolve()
asuri = p.as_uri()
manual = "file:///" + str(p).replace('\\\\', '/')
encoded_path = asuri[8:]
decoded_path = manual[8:]

print('sample_file:', p)
print('as_uri:', asuri)
print('manual:', manual)
print('as_uri[8:]:', encoded_path)
print('manual[8:]:', decoded_path)
print('exists p:', p.exists())
print('exists as_uri_path:', os.path.exists(encoded_path))
print('exists manual_path:', os.path.exists(decoded_path))

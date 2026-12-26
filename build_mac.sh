#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"

python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt

rm -rf build dist

pyinstaller \
  --noconfirm \
  --windowed \
  --name "Video Downloader" \
  --icon "assets/icon.icns" \
  --add-data "assets:assets" \
  --collect-all customtkinter \
  --collect-all certifi \
  main.py

ARCH=$(uname -m)
ZIP_NAME="VideoDownloader-macOS-${ARCH}.zip"

cd dist
ditto -c -k --sequesterRsrc --keepParent "Video Downloader.app" "${ZIP_NAME}"
echo "Сборка готова: dist/Video Downloader.app и dist/${ZIP_NAME}"

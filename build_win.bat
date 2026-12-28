@echo off
setlocal

python -m pip install --upgrade pip
python -m pip install -r requirements.txt

rmdir /s /q build 2>nul
rmdir /s /q dist 2>nul

pyinstaller ^
  --noconfirm ^
  --onefile ^
  --windowed ^
  --noupx ^
  --version-file "assets\win_version_info.txt" ^
  --name "VideoDownloader-Windows-x64" ^
  --icon "assets\icon.ico" ^
  --add-data "assets;assets" ^
  --collect-all customtkinter ^
  --collect-all certifi ^
  main.py

echo Сборка готова: dist\VideoDownloader-Windows-x64.exe
endlocal

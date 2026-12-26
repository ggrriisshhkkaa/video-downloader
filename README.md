# Video Downloader ✿

Минималистичный загрузчик видео и аудио для **macOS** и **Windows** на базе `customtkinter` + `yt-dlp` + `FFmpeg`.

<p align="center">
  <img src="docs/preview-light.png" width="380" alt="Светлая тема" />
  <img src="docs/preview-dark.png" width="380" alt="Тёмная тема" />
</p>

## Возможности
- **Лёгкий установщик:** внутри приложения только интерфейс; при первом запуске автоматически скачиваются недостающие компоненты (`yt-dlp`, `ffmpeg`, `deno`) в пользовательскую папку данных:
  - macOS: `~/Library/Application Support/VideoDownloader/bin/`
  - Windows: `%APPDATA%\VideoDownloader\bin\`
- **Тихое автообновление `yt-dlp`:** проверяется раз в 24 часа в фоне и обновляется **без перезапуска**.
- **Автообновление самого приложения:** проверяет GitHub Releases в фоне и показывает минималистичное окно «Обновить и перезапустить».
- **Светлая, тёмная и системная темы:** переключаются в окне **Настройки** (`⌘,` / `Ctrl+,`) вместе с объёмной иконкой `✿`.
- **Кнопка «Автозагрузка»:** включена по умолчанию — добавленная ссылка сразу начинает скачиваться.
- **Поддержка плейлистов**, выбор качества (`Max`, `1080p`, `720p`), режимы `MP3` / `WAV`, скачивание без звука (`🔇`), автоконвертация `AV1 → H.264`, автоопределение браузера по умолчанию для cookies YouTube.

## Скачать готовую версию
Перейдите во вкладку [**Releases**](https://github.com/ggrriisshhkkaa/video-downloader/releases/latest) и скачайте файл для вашей системы:
- **macOS (Apple Silicon M1–M4):** `VideoDownloader-macOS-arm64.zip`
- **macOS (Intel):** `VideoDownloader-macOS-x64.zip`
- **Windows 10/11 (x64):** `VideoDownloader-Windows-x64.exe`

## Запуск из исходников
```bash
pip install -r requirements.txt
python3 main.py
```

## Выпуск новой версии
1. Увеличьте `APP_VERSION` и `APP_VERSION_DISPLAY` в `app/constants.py`.
2. Закоммитьте изменения и отправьте тег версии (например, `v3.0.1`):
   ```bash
   git add .
   git commit -m "Release v3.0.1"
   git push
   git tag v3.0.1
   git push origin v3.0.1
   ```
GitHub Actions автоматически соберёт файлы под macOS и Windows и опубликует релиз — у пользователей появится окно «Обновить и перезапустить».

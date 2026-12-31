import os
import sys
from pathlib import Path

APP_NAME = "Video Downloader"
APP_ID = "VideoDownloader"
APP_VERSION = "3.1.1"
APP_VERSION_DISPLAY = "3.1.1"
APP_AUTHOR = "гришка ✿"

# Адрес GitHub-репозитория для автообновления приложения и отправки баг-репортов
GITHUB_REPO = "ggrriisshhkkaa/video-downloader"

# Адаптивная палитра: (Мягкая светлая тема macOS, Тёмная тема macOS)
MAC_BG = ("#ECECF0", "#1C1C1E")
MAC_PANEL = ("#FBFBFD", "#2C2C2E")
MAC_CONTROL = ("#E2E2E8", "#2C2C2E")
MAC_FIELD = ("#E2E2E8", "#3A3A3C")       # Контролы внутри карточек MAC_PANEL (чётко видны в тёмной теме!)
MAC_FIELD_BTN = ("#D2D2DC", "#4A4A4F")   # Кнопка-стрелка выпадающего списка внутри карточки
MAC_SEG_TRACK = ("#E2E2E8", "#1C1C1E")   # Утопленный трек сегмент-кнопки внутри карточки
MAC_HOVER = ("#D6D6DE", "#48484D")
MAC_BLUE = ("#007AFF", "#0A84FF")
MAC_BLUE_HOVER = ("#0062CC", "#0066CC")
MAC_GREEN = ("#28CD41", "#32D74B")
MAC_RED = ("#FF3B30", "#FF453A")
MAC_TEXT_MAIN = ("#1D1D1F", "#FFFFFF")
MAC_TEXT_SUB = ("#636366", "#98989D")
MAC_BORDER = ("#D2D2D9", "#3A3A3C")
MAC_SEP = ("#D5D5DC", "#3A3A3C")
MAC_SCROLLBAR = ("#C2C2CA", "#48484A")

# Кроссплатформенные шрифты
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

_UI_FONT = "SF Pro Text" if IS_MAC else ("Segoe UI" if IS_WIN else "DejaVu Sans")
_MONO_FONT = "Menlo" if IS_MAC else ("Consolas" if IS_WIN else "Monospace")

FONT_MAIN = (_UI_FONT, 13)
FONT_BOLD = (_UI_FONT, 13, "bold")
FONT_SMALL = (_UI_FONT, 11)
FONT_MONO = (_MONO_FONT, 10)


def get_resource_path(relative_path: str) -> Path:
    """Находит ресурс (например assets/icon.png) как в исходниках, так и внутри PyInstaller."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass) / relative_path
    return Path(__file__).resolve().parent.parent / relative_path


def get_app_data_dir() -> Path:
    """Папка данных приложения (конфиг и обновляемые бинарники)."""
    if IS_MAC:
        base = Path.home() / "Library" / "Application Support" / APP_ID
    elif IS_WIN:
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        base = Path(appdata) / APP_ID
    else:
        xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        base = Path(xdg) / APP_ID
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_bin_dir() -> Path:
    """Папка для автоматически устанавливаемых и обновляемых утилит (yt-dlp, ffmpeg, deno)."""
    bin_dir = get_app_data_dir() / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    return bin_dir


def get_subprocess_kwargs() -> dict:
    """
    Безопасные параметры subprocess:
    - На Windows скрывает чёрное окно консоли (CREATE_NO_WINDOW).
    - Принудительно включает UTF-8 (PYTHONUTF8=1 / PYTHONIOENCODING=utf-8),
      чтобы кириллица в названиях видео и путях на русской Windows не превращалась в кракозябры.
    """
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    kwargs: dict = {"env": env}
    if IS_WIN:
        kwargs["creationflags"] = getattr(
            __import__("subprocess"), "CREATE_NO_WINDOW", 0x08000000
        )
    return kwargs

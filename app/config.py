import json
import os
import plistlib
from pathlib import Path
from typing import Any

from app.constants import IS_MAC, IS_WIN, get_app_data_dir

SUPPORTED_BROWSERS = (
    ("Chrome", "Яндекс", "Safari", "Firefox", "Edge", "Brave")
    if IS_MAC
    else ("Chrome", "Яндекс", "Edge", "Firefox", "Brave")
)
ALL_KNOWN_BROWSERS = ("Chrome", "Яндекс", "Safari", "Firefox", "Edge", "Brave")


def get_browser_data_dir(name: str) -> Path | None:
    """Путь к папке профиля/cookies браузера на macOS и Windows."""
    home = Path.home()
    if IS_MAC:
        mapping = {
            "Chrome": home / "Library" / "Application Support" / "Google" / "Chrome",
            "Яндекс": home / "Library" / "Application Support" / "Yandex" / "YandexBrowser",
            "Brave": home / "Library" / "Application Support" / "BraveSoftware" / "Brave-Browser",
            "Edge": home / "Library" / "Application Support" / "Microsoft Edge",
            "Firefox": home / "Library" / "Application Support" / "Firefox" / "Profiles",
            "Safari": home / "Library" / "Containers" / "com.apple.Safari" / "Data" / "Library" / "Cookies",
        }
        return mapping.get(name)

    if IS_WIN:
        local = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        roaming = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        mapping = {
            "Chrome": local / "Google" / "Chrome" / "User Data",
            "Яндекс": local / "Yandex" / "YandexBrowser" / "User Data",
            "Edge": local / "Microsoft" / "Edge" / "User Data",
            "Brave": local / "BraveSoftware" / "Brave-Browser" / "User Data",
            "Firefox": roaming / "Mozilla" / "Firefox" / "Profiles",
        }
        return mapping.get(name)

    return None


def get_yt_dlp_browser_spec(name: str) -> str | None:
    """Возвращает аргумент для --cookies-from-browser (включая Яндекс Браузер на Chromium)."""
    if name == "Яндекс":
        data_dir = get_browser_data_dir("Яндекс")
        if data_dir:
            return f"chrome:{data_dir}"
        return None
    mapping = {
        "Chrome": "chrome",
        "Safari": "safari",
        "Firefox": "firefox",
        "Edge": "edge",
        "Brave": "brave",
    }
    return mapping.get(name)


def check_browser_cookies_access(name: str) -> str:
    """
    Проверяет доступ к папке cookies браузера из главного процесса приложения.
    На macOS обращение из главного процесса вызывает системный запрос разрешения
    (если ОС его поддерживает), либо возвращает 'permission_denied'.
    Возвращает: 'ok' | 'permission_denied' | 'not_found'
    """
    if not IS_MAC or name not in ALL_KNOWN_BROWSERS:
        return "ok"
    data_dir = get_browser_data_dir(name)
    if not data_dir:
        return "ok"
    try:
        with os.scandir(data_dir) as it:
            next(it, None)
        return "ok"
    except PermissionError:
        return "permission_denied"
    except FileNotFoundError:
        return "not_found"
    except OSError:
        return "ok"


def is_browser_installed(name: str) -> bool:
    """Проверяет, установлен ли конкретный браузер на компьютере."""
    if IS_MAC:
        mac_paths = {
            "Chrome": "/Applications/Google Chrome.app",
            "Яндекс": "/Applications/Yandex.app",
            "Safari": "/Applications/Safari.app",
            "Firefox": "/Applications/Firefox.app",
            "Edge": "/Applications/Microsoft Edge.app",
            "Brave": "/Applications/Brave Browser.app",
        }
        p = mac_paths.get(name)
        return bool(p and os.path.exists(p))

    if IS_WIN:
        pf = Path(os.environ.get("PROGRAMFILES") or r"C:\Program Files")
        pf86 = Path(os.environ.get("PROGRAMFILES(X86)") or r"C:\Program Files (x86)")
        local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        win_paths = {
            "Chrome": [
                pf / "Google" / "Chrome" / "Application" / "chrome.exe",
                pf86 / "Google" / "Chrome" / "Application" / "chrome.exe",
                local / "Google" / "Chrome" / "Application" / "chrome.exe",
            ],
            "Яндекс": [
                local / "Yandex" / "YandexBrowser" / "Application" / "browser.exe",
                pf / "Yandex" / "YandexBrowser" / "Application" / "browser.exe",
                pf86 / "Yandex" / "YandexBrowser" / "Application" / "browser.exe",
            ],
            "Edge": [
                pf86 / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                pf / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            ],
            "Firefox": [
                pf / "Mozilla Firefox" / "firefox.exe",
                pf86 / "Mozilla Firefox" / "firefox.exe",
            ],
            "Brave": [
                pf / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
                pf86 / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
                local / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
            ],
        }
        return any(p.exists() for p in win_paths.get(name, []))

    return False


def _detect_os_default_browser() -> str | None:
    """Определяет системный браузер по умолчанию (macOS LaunchServices / Windows Registry)."""
    if IS_MAC:
        plist_path = (
            Path.home()
            / "Library"
            / "Preferences"
            / "com.apple.LaunchServices"
            / "com.apple.launchservices.secure.plist"
        )
        bundle_map = {
            "com.google.chrome": "Chrome",
            "ru.yandex.desktop.yandex-browser": "Яндекс",
            "com.apple.safari": "Safari",
            "org.mozilla.firefox": "Firefox",
            "com.microsoft.edgemac": "Edge",
            "com.brave.browser": "Brave",
        }
        try:
            if plist_path.is_file():
                with open(plist_path, "rb") as f:
                    data = plistlib.load(f)
                for handler in data.get("LSHandlers", []):
                    scheme = str(handler.get("LSHandlerURLScheme", "")).lower()
                    if scheme in ("https", "http"):
                        bundle = str(handler.get("LSHandlerRoleAll", "")).lower()
                        if bundle in bundle_map:
                            return bundle_map[bundle]
        except Exception:
            pass
        return None

    if IS_WIN:
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice",
            ) as key:
                prog_id = str(winreg.QueryValueEx(key, "ProgId")[0]).lower()
            if "yandex" in prog_id:
                return "Яндекс"
            if "chrome" in prog_id:
                return "Chrome"
            if "edge" in prog_id:
                return "Edge"
            if "firefox" in prog_id:
                return "Firefox"
            if "brave" in prog_id:
                return "Brave"
        except Exception:
            pass
        return None

    return None


def detect_default_cookies_mode() -> str:
    """
    Автоматически выбирает браузер для cookies:
    1. Системный браузер по умолчанию (если он поддерживается и установлен).
    2. Первый найденный установленный браузер.
    3. Если ни одного нет — «Выкл».
    """
    os_default = _detect_os_default_browser()
    if os_default and is_browser_installed(os_default):
        return os_default

    for candidate in SUPPORTED_BROWSERS:
        if is_browser_installed(candidate):
            return candidate

    return "Выкл"


class AppConfig:
    """Хранение настроек приложения с миграцией старого конфига."""

    def __init__(self) -> None:
        self.path: Path = get_app_data_dir() / "config.json"
        self._legacy_path: Path = Path.home() / ".video_downloader_config.json"
        self.data: dict[str, Any] = self._load()

    def _defaults(self) -> dict[str, Any]:
        return {
            "cookies_mode": detect_default_cookies_mode(),
            "cookies_file_path": "",
            "auto_download": True,
            "theme": "system",  # "system" | "dark" | "light"
            "download_dir": str(Path.home() / "Downloads" / "VideoDownloads"),
            "last_yt_dlp_update_check": 0.0,
        }

    def _load(self) -> dict[str, Any]:
        defaults = self._defaults()
        source = self.path if self.path.exists() else (
            self._legacy_path if self._legacy_path.exists() else None
        )
        if source:
            try:
                with open(source, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    defaults.update(loaded)
            except Exception:
                pass
            if source == self._legacy_path:
                self.data = defaults
                self.save()

        saved_browser = defaults.get("cookies_mode", "Выкл")
        if saved_browser in ALL_KNOWN_BROWSERS and (
            saved_browser not in SUPPORTED_BROWSERS or not is_browser_installed(saved_browser)
        ):
            defaults["cookies_mode"] = detect_default_cookies_mode()

        return defaults

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any, save: bool = True) -> None:
        self.data[key] = value
        if save:
            self.save()

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.path.with_suffix(".tmp")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.path)
        except Exception:
            pass

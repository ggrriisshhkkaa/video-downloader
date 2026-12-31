import os
import platform
import shlex
import subprocess
import sys
import tempfile
import webbrowser
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app.binaries import download_file, fetch_json
from app.constants import APP_VERSION, GITHUB_REPO, IS_MAC, IS_WIN, get_subprocess_kwargs


@dataclass
class AppUpdateInfo:
    version: str
    release_url: str
    asset_url: str | None
    asset_name: str | None
    notes: str


def _parse_version(v: str) -> tuple[int, ...]:
    cleaned = v.strip().lstrip("vV")
    parts = []
    for token in cleaned.split("."):
        num = ""
        for ch in token:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num) if num else 0)
    return tuple(parts)


def is_newer_version(remote: str, local: str = APP_VERSION) -> bool:
    return _parse_version(remote) > _parse_version(local)


def _select_platform_asset(assets: list[dict]) -> tuple[str | None, str | None]:
    """Подбирает подходящий файл релиза для текущей ОС и архитектуры."""
    arch = platform.machine().lower()
    is_arm = arch in ("arm64", "aarch64")

    candidates: list[tuple[int, str, str]] = []
    for asset in assets:
        name = str(asset.get("name", ""))
        url = str(asset.get("browser_download_url", ""))
        low = name.lower()
        if not url:
            continue

        if IS_MAC:
            if not low.endswith(".zip"):
                continue
            if "mac" in low or "darwin" in low or "osx" in low:
                score = 10
                if is_arm and ("arm64" in low or "apple" in low):
                    score += 5
                elif not is_arm and ("x64" in low or "intel" in low or "x86_64" in low):
                    score += 5
                elif "universal" in low:
                    score += 3
                candidates.append((score, name, url))
        elif IS_WIN:
            if not (low.endswith(".exe") or low.endswith(".zip")):
                continue
            if "win" in low or low.endswith(".exe"):
                score = 10
                if low.endswith(".exe"):
                    score += 5
                candidates.append((score, name, url))

    if not candidates:
        return None, None
    candidates.sort(key=lambda x: x[0], reverse=True)
    _, best_name, best_url = candidates[0]
    return best_url, best_name


def check_app_update() -> AppUpdateInfo | None:
    """Проверяет наличие новой версии самого приложения на GitHub Releases."""
    if not GITHUB_REPO or "/" not in GITHUB_REPO:
        return None

    try:
        data = fetch_json(
            f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
            timeout=15,
        )
        tag = str(data.get("tag_name", "")).strip()
        if not tag or not is_newer_version(tag, APP_VERSION):
            return None

        asset_url, asset_name = _select_platform_asset(data.get("assets", []))
        return AppUpdateInfo(
            version=tag.lstrip("vV"),
            release_url=str(data.get("html_url", f"https://github.com/{GITHUB_REPO}/releases")),
            asset_url=asset_url,
            asset_name=asset_name,
            notes=str(data.get("body", "")).strip(),
        )
    except Exception:
        return None


def _get_mac_app_bundle_path() -> Path | None:
    exe = Path(sys.executable).resolve()
    for parent in exe.parents:
        if parent.suffix == ".app":
            return parent
    return None


def can_self_replace() -> bool:
    if not getattr(sys, "frozen", False):
        return False
    if IS_MAC:
        return _get_mac_app_bundle_path() is not None
    return IS_WIN


def download_and_apply_update(
    info: AppUpdateInfo,
    progress_cb: Callable[[float], None] | None = None,
) -> tuple[bool, str]:
    """Скачивает релиз и запускает фоновый скрипт замены + перезапуска."""
    if not info.asset_url or not can_self_replace():
        webbrowser.open(info.release_url)
        return False, "Открыта страница загрузки новой версии."

    work_dir = Path(tempfile.mkdtemp(prefix="vd_update_"))
    archive_path = work_dir / (info.asset_name or "update_asset")
    download_file(info.asset_url, archive_path, progress_cb=progress_cb, timeout=300)

    pid = os.getpid()

    if IS_MAC:
        app_bundle = _get_mac_app_bundle_path()
        if not app_bundle:
            webbrowser.open(info.release_url)
            return False, "Не удалось определить путь .app."

        extract_dir = work_dir / "extracted"
        extract_dir.mkdir(exist_ok=True)
        # На macOS обязательно распаковываем через системный ditto, т.к. zipfile.extractall()
        # стирает права на запуск (+x) и ломает симлинки внутри .app!
        subprocess.run(
            ["/usr/bin/ditto", "-x", "-k", str(archive_path), str(extract_dir)],
            check=True,
        )

        new_apps = [p for p in extract_dir.rglob("*.app") if "__MACOSX" not in p.parts]
        if not new_apps:
            raise RuntimeError("В архиве обновления не найден файл .app")
        new_app = new_apps[0]

        script_path = work_dir / "apply_update.sh"
        q_bundle = shlex.quote(str(app_bundle))
        q_backup = shlex.quote(f"{app_bundle}.old")
        q_new = shlex.quote(str(new_app))
        q_work = shlex.quote(str(work_dir))
        script = f"""#!/bin/bash
set -e
while kill -0 {pid} 2>/dev/null; do sleep 0.3; done
rm -rf {q_backup}
mv {q_bundle} {q_backup}
if /usr/bin/ditto {q_new} {q_bundle}; then
    rm -rf {q_backup}
else
    mv {q_backup} {q_bundle}
    exit 1
fi
chmod +x {q_bundle}/Contents/MacOS/* 2>/dev/null || true
xattr -dr com.apple.quarantine {q_bundle} 2>/dev/null || true
open -n {q_bundle}
rm -rf {q_work}
"""
        script_path.write_text(script, encoding="utf-8")
        os.chmod(script_path, 0o755)
        subprocess.Popen(["/bin/bash", str(script_path)], start_new_session=True)
        return True, "Перезапуск для завершения обновления..."

    if IS_WIN:
        current_exe = Path(sys.executable).resolve()
        new_exe = archive_path
        if archive_path.suffix.lower() == ".zip":
            extract_dir = work_dir / "extracted"
            extract_dir.mkdir(exist_ok=True)
            with zipfile.ZipFile(archive_path, "r") as zf:
                zf.extractall(extract_dir)
            exes = list(extract_dir.rglob("*.exe"))
            if not exes:
                raise RuntimeError("В архиве обновления не найден .exe")
            new_exe = exes[0]

        bat_path = work_dir / "apply_update.bat"
        bat = f"""@echo off
chcp 65001 >NUL
:wait
tasklist /FI "PID eq {pid}" 2>NUL | find /I "{pid}" >NUL
if "%ERRORLEVEL%"=="0" (
    timeout /t 1 /nobreak >NUL
    goto wait
)
set /a tries=0
:copy_loop
copy /Y "{new_exe}" "{current_exe}" >NUL 2>&1
if errorlevel 1 (
    set /a tries+=1
    if %tries% lss 5 (
        timeout /t 1 /nobreak >NUL
        goto copy_loop
    )
)
start "" "{current_exe}"
rmdir /S /Q "{work_dir}" >NUL 2>&1
"""
        bat_path.write_text(bat, encoding="utf-8")
        subprocess.Popen(["cmd", "/c", str(bat_path)], **get_subprocess_kwargs())
        return True, "Перезапуск для завершения обновления..."

    webbrowser.open(info.release_url)
    return False, "Открыта страница загрузки."

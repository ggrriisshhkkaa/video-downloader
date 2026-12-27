import glob
import gzip
import json
import os
import platform
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

from app.config import AppConfig
from app.constants import APP_VERSION, IS_MAC, IS_WIN, get_bin_dir, get_subprocess_kwargs

YT_DLP_UPDATE_INTERVAL = 24 * 60 * 60  # Проверять yt-dlp раз в 24 часа
USER_AGENT = f"VideoDownloader/{APP_VERSION}"


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _is_ssl_error(err: Exception) -> bool:
    if isinstance(err, ssl.SSLError):
        return True
    if isinstance(err, urllib.error.URLError) and isinstance(err.reason, ssl.SSLError):
        return True
    return "CERTIFICATE_VERIFY_FAILED" in str(err) or "SSL" in str(err).upper()


def fetch_json(url: str, timeout: int = 15) -> dict[str, Any]:
    """Загружает JSON (с автоматическим резервом через системный curl при ошибке SSL Python)."""
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, context=_ssl_context(), timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as err:
        curl_bin = shutil.which("curl")
        if not curl_bin or not _is_ssl_error(err):
            raise
        res = subprocess.run(
            [
                curl_bin,
                "-fsSL",
                "--connect-timeout", "10",
                "--max-time", str(timeout),
                "-H", "Accept: application/vnd.github+json",
                "-A", USER_AGENT,
                url,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            **get_subprocess_kwargs(),
        )
        if res.returncode == 0 and res.stdout.strip():
            return json.loads(res.stdout)
        raise err


def download_file(
    url: str,
    dest: Path,
    progress_cb: Callable[[float], None] | None = None,
    timeout: int = 60,
) -> None:
    """Скачивает файл атомарно через .part (с резервом через curl только при SSL-ошибке)."""
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, context=_ssl_context(), timeout=timeout) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            chunk_size = 64 * 1024
            with open(tmp, "wb") as f:
                while True:
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb and total > 0:
                        progress_cb(min(downloaded / total, 1.0))
        os.replace(tmp, dest)
        return
    except Exception as urllib_err:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass

        curl_bin = shutil.which("curl")
        if not curl_bin or not _is_ssl_error(urllib_err):
            raise

        try:
            res = subprocess.run(
                [
                    curl_bin,
                    "-fsSL",
                    "--connect-timeout", "15",
                    "--max-time", str(max(timeout, 300)),
                    "-A", USER_AGENT,
                    "-o", str(tmp),
                    url,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                **get_subprocess_kwargs(),
            )
            if res.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 1024:
                if progress_cb:
                    progress_cb(1.0)
                os.replace(tmp, dest)
                return
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        raise urllib_err


def _make_executable(path: Path) -> None:
    if IS_WIN:
        return
    try:
        st = os.stat(path)
        os.chmod(path, st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass
    if IS_MAC:
        try:
            subprocess.run(
                ["xattr", "-d", "com.apple.quarantine", str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


def _extract_binaries_from_zip(
    zip_path: Path, target_names: set[str], dest_dir: Path
) -> list[Path]:
    extracted: list[Path] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            base = os.path.basename(member.filename)
            if base.lower() in target_names:
                out_path = dest_dir / base
                tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
                with zf.open(member) as src, open(tmp_path, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.replace(tmp_path, out_path)
                _make_executable(out_path)
                extracted.append(out_path)
    return extracted


class BinaryManager:
    """
    Управляет внешними утилитами (yt-dlp, ffmpeg, deno/node):
    - Хранит управляемые копии в Application Support / AppData (bin/).
    - Умный режим: yt-dlp всегда свой управляемый; ffmpeg и node/deno подхватываются
      из системы (Homebrew и др.) либо докачиваются с GitHub Releases при отсутствии.
    """

    def __init__(self) -> None:
        self.bin_dir: Path = get_bin_dir()
        self._extend_env_path()
        self.yt_dlp_path: str = ""
        self.ffmpeg_path: str = ""
        self.js_runtime: tuple[str, str] | None = None  # ("deno" | "node", path)
        self._yt_dlp_version_cache: str | None = None
        self.refresh_paths()

    def _extend_env_path(self) -> None:
        extra = [str(self.bin_dir)]
        if IS_MAC:
            extra.extend([
                "/opt/homebrew/bin",
                "/usr/local/bin",
                "/usr/bin",
                os.path.expanduser("~/.local/bin"),
            ])
            extra.extend(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin")))
        elif not IS_WIN:
            extra.extend(["/usr/local/bin", os.path.expanduser("~/.local/bin")])

        current = os.environ.get("PATH", "")
        parts = current.split(os.pathsep) if current else []
        for p in reversed(extra):
            if p and os.path.exists(p) and p not in parts:
                parts.insert(0, p)
        os.environ["PATH"] = os.pathsep.join(parts)

    def _exe(self, name: str) -> str:
        return f"{name}.exe" if IS_WIN else name

    def _find_binary(self, name: str) -> str | None:
        filename = self._exe(name)

        managed = self.bin_dir / filename
        if managed.is_file():
            return str(managed)

        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass) / "bin" / filename
            if bundled.is_file():
                return str(bundled)

        return shutil.which(name)

    def refresh_paths(self) -> None:
        self.yt_dlp_path = self._find_binary("yt-dlp") or self._exe("yt-dlp")
        self.ffmpeg_path = self._find_binary("ffmpeg") or self._exe("ffmpeg")

        deno = self._find_binary("deno")
        node = self._find_binary("node")
        if deno:
            self.js_runtime = ("deno", deno)
        elif node:
            self.js_runtime = ("node", node)
        else:
            self.js_runtime = None

    def js_runtime_arg(self) -> str | None:
        if not self.js_runtime:
            return None
        name, path = self.js_runtime
        return f"{name}:{path}"

    def missing_components(self) -> list[str]:
        self.refresh_paths()
        missing: list[str] = []
        if not (self.bin_dir / self._exe("yt-dlp")).is_file():
            missing.append("yt-dlp")
        if not self._find_binary("ffmpeg"):
            missing.append("ffmpeg")
        if not self.js_runtime:
            missing.append("deno")
        return missing

    def has_working_components(self) -> bool:
        self.refresh_paths()
        return bool(self._find_binary("yt-dlp") and self._find_binary("ffmpeg"))

    def install_missing(
        self,
        progress_cb: Callable[[str, float], None] | None = None,
    ) -> list[str]:
        missing = self.missing_components()
        if not missing:
            return []

        errors: list[str] = []
        total_steps = len(missing)

        for idx, comp in enumerate(missing):
            base_progress = idx / total_steps
            step_span = 1.0 / total_steps

            def _sub_progress(frac: float, label: str = comp) -> None:
                if progress_cb:
                    progress_cb(f"Установка {label}...", base_progress + frac * step_span)

            try:
                if progress_cb:
                    progress_cb(f"Загрузка {comp}...", base_progress)
                if comp == "yt-dlp":
                    self._install_yt_dlp(_sub_progress)
                elif comp == "ffmpeg":
                    self._install_ffmpeg(_sub_progress)
                elif comp == "deno":
                    self._install_deno(_sub_progress)
            except Exception as e:
                errors.append(f"{comp}: {e}")

        self.refresh_paths()
        if progress_cb and not errors:
            progress_cb("Готово", 1.0)
        return errors

    def _yt_dlp_download_url(self) -> str:
        if IS_MAC:
            return "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_macos"
        if IS_WIN:
            return "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
        return "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux"

    def _install_yt_dlp(self, progress_cb: Callable[[float], None] | None = None) -> None:
        dest = self.bin_dir / self._exe("yt-dlp")
        download_file(self._yt_dlp_download_url(), dest, progress_cb=progress_cb, timeout=45)
        _make_executable(dest)
        self._yt_dlp_version_cache = None

    def _install_ffmpeg(self, progress_cb: Callable[[float], None] | None = None) -> None:
        """Скачивает статический ffmpeg напрямую с GitHub Releases (macOS и Windows)."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            if IS_WIN:
                # 1. Быстрый компактный бинарник (~30 МБ) с eugeneware/ffmpeg-static
                try:
                    release = fetch_json(
                        "https://api.github.com/repos/eugeneware/ffmpeg-static/releases/latest",
                        timeout=15,
                    )
                    asset_url = ""
                    for asset in release.get("assets", []):
                        if str(asset.get("name", "")) == "ffmpeg-win32-x64.gz":
                            asset_url = str(asset.get("browser_download_url", ""))
                            break
                    if asset_url:
                        gz_path = tmp / "ffmpeg-win32-x64.gz"
                        download_file(asset_url, gz_path, progress_cb=progress_cb, timeout=180)
                        out_path = self.bin_dir / "ffmpeg.exe"
                        tmp_out = out_path.with_suffix(".tmp")
                        with gzip.open(gz_path, "rb") as src, open(tmp_out, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        os.replace(tmp_out, out_path)
                        return
                except Exception:
                    pass

                # 2. Резерв: официальная сборка yt-dlp/FFmpeg-Builds
                zip_path = tmp / "ffmpeg.zip"
                url = "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"
                download_file(url, zip_path, progress_cb=progress_cb, timeout=180)
                if not _extract_binaries_from_zip(zip_path, {"ffmpeg.exe"}, self.bin_dir):
                    raise RuntimeError("В архиве не найден ffmpeg.exe")
                return

            if IS_MAC:
                arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
                target_asset = f"ffmpeg-darwin-{arch}.gz"
                release = fetch_json(
                    "https://api.github.com/repos/eugeneware/ffmpeg-static/releases/latest",
                    timeout=15,
                )
                asset_url = ""
                for asset in release.get("assets", []):
                    if str(asset.get("name", "")) == target_asset:
                        asset_url = str(asset.get("browser_download_url", ""))
                        break
                if not asset_url:
                    raise RuntimeError(f"Не найден релиз {target_asset} на GitHub")

                gz_path = tmp / target_asset
                download_file(asset_url, gz_path, progress_cb=progress_cb, timeout=90)

                out_path = self.bin_dir / "ffmpeg"
                tmp_out = out_path.with_suffix(".tmp")
                with gzip.open(gz_path, "rb") as src, open(tmp_out, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.replace(tmp_out, out_path)
                _make_executable(out_path)
                return

            raise RuntimeError("Установите ffmpeg через пакетный менеджер вашей ОС.")

    def _install_deno(self, progress_cb: Callable[[float], None] | None = None) -> None:
        if IS_WIN:
            url = "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"
            target = {"deno.exe"}
        elif IS_MAC:
            arch = "aarch64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
            url = f"https://github.com/denoland/deno/releases/latest/download/deno-{arch}-apple-darwin.zip"
            target = {"deno"}
        else:
            url = "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-unknown-linux-gnu.zip"
            target = {"deno"}

        with tempfile.TemporaryDirectory() as tmp_dir:
            zip_path = Path(tmp_dir) / "deno.zip"
            download_file(url, zip_path, progress_cb=progress_cb, timeout=90)
            if not _extract_binaries_from_zip(zip_path, target, self.bin_dir):
                raise RuntimeError("В архиве не найден deno")

    def get_local_yt_dlp_version(self, use_cache: bool = True) -> str | None:
        if use_cache and self._yt_dlp_version_cache:
            return self._yt_dlp_version_cache
        if not self._find_binary("yt-dlp"):
            return None
        try:
            res = subprocess.run(
                [self.yt_dlp_path, "--version"],
                capture_output=True,
                text=True,
                timeout=15,
                **get_subprocess_kwargs(),
            )
            if res.returncode == 0 and res.stdout.strip():
                self._yt_dlp_version_cache = res.stdout.strip()
                return self._yt_dlp_version_cache
        except Exception:
            pass
        return None

    def update_yt_dlp_silently(self, config: AppConfig, force: bool = False) -> bool:
        """Тихо проверяет и обновляет yt-dlp раз в 24 часа без перезапуска."""
        now = time.time()
        last_check = float(config.get("last_yt_dlp_update_check", 0.0) or 0.0)
        if not force and (now - last_check) < YT_DLP_UPDATE_INTERVAL:
            return False

        managed_path = self.bin_dir / self._exe("yt-dlp")
        if not managed_path.is_file() and not force:
            config.set("last_yt_dlp_update_check", now)
            return False

        try:
            release = fetch_json(
                "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest",
                timeout=15,
            )
            latest_tag = str(release.get("tag_name", "")).strip()
            config.set("last_yt_dlp_update_check", now)

            if not latest_tag:
                return False

            local_ver = self.get_local_yt_dlp_version()
            if local_ver and local_ver == latest_tag:
                return False

            self._install_yt_dlp()
            self._yt_dlp_version_cache = latest_tag
            self.refresh_paths()
            return True
        except Exception:
            return False

    def get_component_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {
            "yt-dlp": self.get_local_yt_dlp_version() or "не найден",
        }

        ff_ver = "не найден"
        if self._find_binary("ffmpeg"):
            try:
                res = subprocess.run(
                    [self.ffmpeg_path, "-version"],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    **get_subprocess_kwargs(),
                )
                if res.returncode == 0 and res.stdout:
                    parts = res.stdout.splitlines()[0].split()
                    ff_ver = parts[2] if len(parts) >= 3 else "установлен"
            except Exception:
                ff_ver = "установлен"
        versions["ffmpeg"] = ff_ver

        js_ver = "не найден"
        if self.js_runtime:
            name, path = self.js_runtime
            try:
                res = subprocess.run(
                    [path, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    **get_subprocess_kwargs(),
                )
                if res.returncode == 0 and res.stdout:
                    first = res.stdout.splitlines()[0].strip()
                    js_ver = f"{name} ({first.split()[-1]})"
                else:
                    js_ver = name
            except Exception:
                js_ver = name
        versions["js"] = js_ver
        return versions

    def check_and_update_all_components(
        self,
        config: AppConfig,
        status_cb: Callable[[str], None] | None = None,
    ) -> list[str]:
        summary: list[str] = []

        missing = self.missing_components()
        if missing:
            if status_cb:
                status_cb(f"Установка: {', '.join(missing)}...")
            errs = self.install_missing()
            if errs:
                summary.append(f"Ошибки установки: {'; '.join(errs)}")
            else:
                summary.append(f"Установлено: {', '.join(missing)}")

        if status_cb:
            status_cb("Проверка yt-dlp...")
        managed_yt = self.bin_dir / self._exe("yt-dlp")
        if managed_yt.is_file():
            updated_yt = self.update_yt_dlp_silently(config, force=True)
            ver = self.get_local_yt_dlp_version() or "ок"
            summary.append(
                f"yt-dlp: обновлён до {ver}" if updated_yt else f"yt-dlp: актуально ({ver})"
            )
        else:
            ver = self.get_local_yt_dlp_version() or "ок"
            summary.append(f"yt-dlp: системный ({ver})")

        managed_deno = self.bin_dir / self._exe("deno")
        if managed_deno.is_file():
            if status_cb:
                status_cb("Проверка Deno...")
            try:
                release = fetch_json(
                    "https://api.github.com/repos/denoland/deno/releases/latest",
                    timeout=12,
                )
                latest_deno = str(release.get("tag_name", "")).lstrip("v")
                res = subprocess.run(
                    [str(managed_deno), "--version"],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    **get_subprocess_kwargs(),
                )
                local_deno = (
                    res.stdout.splitlines()[0].split()[1]
                    if res.returncode == 0 and res.stdout
                    else ""
                )
                if latest_deno and local_deno and latest_deno != local_deno:
                    if status_cb:
                        status_cb(f"Обновление Deno до {latest_deno}...")
                    self._install_deno()
                    summary.append(f"Deno: обновлён до {latest_deno}")
                else:
                    summary.append(f"Deno: актуально ({local_deno or 'ок'})")
            except Exception:
                summary.append("Deno: проверка пропущена")
        versions = self.get_component_versions()
        if not managed_deno.is_file() and self.js_runtime:
            summary.append(f"JS: {versions.get('js', self.js_runtime[0])}")
        summary.append(f"FFmpeg: {versions.get('ffmpeg', 'ок')}")
        self.refresh_paths()
        return summary

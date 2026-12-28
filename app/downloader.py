import locale
import os
import re
import signal
import subprocess
import urllib.parse
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from app.binaries import BinaryManager
from app.config import ALL_KNOWN_BROWSERS, get_yt_dlp_browser_spec
from app.constants import IS_MAC, IS_WIN, get_subprocess_kwargs

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
PLAYLIST_PROGRESS_RE = re.compile(r"Downloading (?:video|item) (\d+) of (\d+)")
MERGING_RE = re.compile(r'Merging formats into\s+["\']?(.*?)["\']?$')
ALREADY_DL_RE = re.compile(r"\[download\]\s+(.*?)\s+has already been downloaded")
AV1_STREAM_RE = re.compile(r"Video:\s*av1\b", re.IGNORECASE)
URL_EXTRACT_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


def decode_subprocess_bytes(raw: bytes) -> str:
    """
    Корректно декодирует вывод yt-dlp / ffmpeg на Windows и macOS без «ромбиков» ():
    сначала пробует UTF-8, а если на Windows бинарник выдал однобайтовую кодировку
    (cp1251 / cp866 / системную) — автоматически декодирует её.
    """
    if not raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    preferred = (locale.getpreferredencoding(False) or "").lower()
    # Если на англоязычной Windows (cp1252) пришли байты кириллицы cp1251 (подряд >= 3 байта 0xC0..0xFF),
    # декодируем как cp1251, чтобы не получить западноевропейские кракозябры.
    has_cyrillic_run = False
    run = 0
    for b in raw:
        if 0xC0 <= b <= 0xFF or b in (0xA8, 0xB8):
            run += 1
            if run >= 3:
                has_cyrillic_run = True
                break
        else:
            run = 0

    candidates = (
        ("cp1251", preferred, "cp866")
        if has_cyrillic_run and preferred not in ("cp1251", "cp866")
        else (preferred, "cp1251", "cp866")
    )
    for enc in candidates:
        if not enc or enc.replace("-", "") == "utf8":
            continue
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


@dataclass
class ErrorDiagnosis:
    """Понятное пользователю описание ошибки и рекомендуемое действие."""
    title: str
    hint: str
    action: str | None = None  # "open_settings" | "macos_permission" | None


def extract_clean_url(raw_text: str) -> str:
    """
    Вытаскивает ссылку из вставленного текста (например, из пересланного сообщения)
    и автоматически разворачивает редиректы поиска Google / Яндекса, если внутри есть прямая ссылка.
    """
    text = raw_text.strip()
    if not text:
        return ""
    m = URL_EXTRACT_RE.search(text)
    if m:
        url = m.group(0).rstrip(".,);!\"'")
    else:
        first_token = text.split()[0]
        url = first_token if first_token.startswith(("http://", "https://")) else "https://" + first_token

    # Пробуем вытащить прямую ссылку из параметров поиска (google.com/url?q=..., yandex.ru/video/...?url=...)
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.netloc or "").lower()
        if any(h in host for h in ("yandex.", "ya.ru", "google.")):
            qs = urllib.parse.parse_qs(parsed.query)
            for key in ("url", "u", "q", "redir", "target"):
                vals = qs.get(key)
                if vals and vals[0].startswith(("http://", "https://")):
                    return vals[0]
    except Exception:
        pass
    return url


def check_search_preview_url(url: str) -> ErrorDiagnosis | None:
    """Проверяет, не вставил ли пользователь ссылку на превью из поиска Яндекса или Google."""
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.netloc or "").lower()
        path = (parsed.path or "").lower()
    except Exception:
        return None

    if ("yandex." in host or host == "ya.ru" or host.endswith(".ya.ru")) and (
        path.startswith("/video") or path.startswith("/search") or path.startswith("/images")
    ):
        return ErrorDiagnosis(
            title="Это ссылка на поиск Яндекса, а не на видео",
            hint="Откройте видео на исходном сайте (Rutube, YouTube, VK) и скопируйте ссылку оттуда.",
        )

    if "google." in host and path.startswith("/search"):
        return ErrorDiagnosis(
            title="Это ссылка на поиск Google, а не на видео",
            hint="Перейдите на сам сайт с видео (YouTube, Rutube, VK) и скопируйте ссылку оттуда.",
        )

    return None


def diagnose_download_error(log_lines: list[str], cookies_mode: str) -> ErrorDiagnosis:
    """Анализирует вывод yt-dlp и возвращает понятное объяснение + подсказку."""
    joined = "\n".join(log_lines).lower()

    # 1. YouTube требует авторизацию / подтверждение «вы не бот» / возрастное ограничение
    if any(
        k in joined
        for k in (
            "sign in to confirm you",
            "confirm you’re not a bot",
            "confirm you're not a bot",
            "sign in to confirm your age",
            "age-restricted",
            "use --cookies-from-browser",
        )
    ):
        return ErrorDiagnosis(
            title="YouTube требует вход в аккаунт",
            hint="Откройте Настройки и выберите браузер, в котором вы вошли в YouTube.",
            action="open_settings",
        )

    # 2. База cookies браузера не найдена или недоступна
    if "could not find" in joined and "cookie" in joined:
        if IS_MAC and cookies_mode in ALL_KNOWN_BROWSERS:
            return ErrorDiagnosis(
                title=f"Нет доступа к cookies {cookies_mode}",
                hint="Дайте приложению «Доступ к диску» в macOS или выберите другой браузер в Настройках.",
                action="macos_permission",
            )
        return ErrorDiagnosis(
            title=f"В {cookies_mode} не найдены cookies YouTube",
            hint="Откройте Настройки и выберите браузер, в котором вы реально пользуетесь YouTube.",
            action="open_settings",
        )

    if any(k in joined for k in ("could not copy", "dpapi", "failed to decrypt", "operation not permitted")):
        if IS_MAC:
            return ErrorDiagnosis(
                title=f"macOS заблокировала cookies {cookies_mode}",
                hint="Разрешите «Доступ к диску» для Video Downloader или выберите другой браузер в Настройках.",
                action="macos_permission",
            )
        return ErrorDiagnosis(
            title=f"Браузер {cookies_mode} заблокировал cookies",
            hint="Закройте браузер на время скачивания или выберите другой браузер в Настройках.",
            action="open_settings",
        )

    # 3. Приватное / удалённое / только для спонсоров
    if any(
        k in joined
        for k in (
            "private video",
            "video unavailable",
            "this video has been removed",
            "members-only",
            "join this channel",
            "account associated with this video has been terminated",
        )
    ):
        return ErrorDiagnosis(
            title="Видео удалено, приватное или закрыто",
            hint="Если у вас есть доступ к нему в браузере — выберите этот браузер в Настройках.",
            action="open_settings",
        )

    # 4. Региональные ограничения
    if any(
        k in joined
        for k in (
            "not available in your country",
            "geo-restricted",
            "uploader has not made this video available",
        )
    ):
        return ErrorDiagnosis(
            title="Видео недоступно в вашем регионе",
            hint="Попробуйте включить или сменить страну в VPN и нажмите ▶.",
        )

    # 5. Прямой эфир / премьера
    if any(k in joined for k in ("live event will begin", "premieres in", "is offline")):
        return ErrorDiagnosis(
            title="Трансляция ещё не началась",
            hint="Дождитесь окончания эфира и попробуйте скачать снова.",
        )

    # 6. Неверная или неподдерживаемая ссылка
    if any(k in joined for k in ("unsupported url", "is not a valid url", "no video formats found")):
        return ErrorDiagnosis(
            title="Ссылка не поддерживается или нет видео",
            hint="Проверьте, что скопировали полную ссылку на страницу с видео.",
        )

    # 7. Ошибки сети / VPN / лимиты
    if any(
        k in joined
        for k in (
            "unable to download webpage",
            "timed out",
            "nameresolutionerror",
            "failed to resolve",
            "connectionreseterror",
            "http error 429",
            "too many requests",
            "network is unreachable",
        )
    ):
        return ErrorDiagnosis(
            title="Проблема с сетью или VPN",
            hint="Проверьте интернет / VPN и нажмите ▶ для повторной попытки.",
        )

    # 8. Нет места на диске или прав на запись
    if any(k in joined for k in ("no space left", "errno 28", "permission denied")):
        return ErrorDiagnosis(
            title="Нет места на диске или прав на запись",
            hint="Освободите место или выберите другую папку для сохранения (📁).",
        )

    # 9. Запасной вариант
    return ErrorDiagnosis(
        title="Не удалось скачать видео",
        hint="Нажмите ℹ чтобы увидеть детали, или обновите движок yt-dlp в Настройках.",
        action="open_settings",
    )


class VideoDownloadTask:
    def __init__(
        self,
        task_id: int,
        url: str,
        format_type: str,
        quality: str,
        is_playlist: bool,
        mute_audio: bool = False,
        download_dir: str = "",
    ) -> None:
        self.id = task_id
        self.url = url
        self.format_type = format_type
        self.quality = quality
        self.is_playlist = is_playlist
        self.mute_audio = mute_audio
        self.download_dir = download_dir

        self.status = "В очереди"
        self.progress = 0.0
        self.process: subprocess.Popen | None = None
        self.log: list[str] = []
        self.title = url
        self.playlist_items: list[str] = []
        self.ui_elements: dict = {}
        self.is_cancelled = False
        self.downloaded_files: list[str] = []
        self.last_error: ErrorDiagnosis | None = None

    def add_log(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log.append(f"[{timestamp}] {message}")
        if len(self.log) > 200:
            self.log = self.log[-150:]


def terminate_process(process: subprocess.Popen | None) -> None:
    """Корректно завершает процесс вместе с дочерними процессами (ffmpeg и т.д.)."""
    if not process:
        return
    try:
        pid = process.pid
        if IS_WIN:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **get_subprocess_kwargs(),
            )
        else:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(os.getpgid(pid), sig)
                except Exception:
                    pass
        try:
            process.terminate()
        except Exception:
            pass
        try:
            process.kill()
        except Exception:
            pass
    except Exception:
        pass


class DownloadEngine:
    """Логика формирования команд yt-dlp, скачивания и постобработки (AV1 -> H.264)."""

    def __init__(self, binaries: BinaryManager) -> None:
        self.binaries = binaries

    def get_base_yt_dlp_args(
        self, url: str, cookies_mode: str, cookies_file_path: str
    ) -> list[str]:
        url_lower = url.lower()
        is_youtube = "youtube.com" in url_lower or "youtu.be" in url_lower

        args = [
            self.binaries.yt_dlp_path,
            "--no-check-certificate",
            "--retries", "10",
            "--fragment-retries", "10",
            "--remote-components", "ejs:github",
        ]

        js_arg = self.binaries.js_runtime_arg()
        if js_arg:
            args.extend(["--js-runtimes", js_arg])

        if not is_youtube:
            ua = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                if IS_WIN
                else "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
            args.extend(["--user-agent", ua])

        browser_spec = get_yt_dlp_browser_spec(cookies_mode)
        if browser_spec:
            args.extend(["--cookies-from-browser", browser_spec])
        elif (
            cookies_mode == "Файл..."
            and cookies_file_path
            and os.path.exists(cookies_file_path)
        ):
            args.extend(["--cookies", cookies_file_path])

        if "smotrim.ru" in url_lower:
            args.extend(["--referer", "https://smotrim.ru/"])

        return args

    def build_download_command(
        self,
        task: VideoDownloadTask,
        cookies_mode: str,
        cookies_file_path: str,
    ) -> list[str]:
        cmd = self.get_base_yt_dlp_args(task.url, cookies_mode, cookies_file_path)
        cmd.extend(["--ffmpeg-location", self.binaries.ffmpeg_path])

        height = task.quality.replace("p", "") if task.quality != "Max" else "9999"

        if task.format_type == "video_audio":
            if task.mute_audio:
                format_selector = (
                    f"bv*[height<={height}][vcodec^=avc1]/"
                    f"bv*[height<={height}]/"
                    f"b[height<={height}]/"
                    f"bestvideo"
                )
                cmd.extend(["-f", format_selector, "--merge-output-format", "mp4"])
            else:
                format_selector = (
                    f"bv*[height<={height}][vcodec^=avc1]+ba[ext=m4a]/"
                    f"bv*[height<={height}]+ba/"
                    f"b[height<={height}]/best"
                )
                cmd.extend([
                    "-f", format_selector,
                    "--merge-output-format", "mp4",
                    "--audio-quality", "0",
                ])
        elif task.format_type == "audio_mp3":
            cmd.extend(["-x", "--audio-format", "mp3", "--audio-quality", "0"])
        elif task.format_type == "audio_wav":
            cmd.extend(["-x", "--audio-format", "wav", "--audio-quality", "0"])

        cmd.extend([
            "-o", os.path.join(task.download_dir, "%(title)s.%(ext)s"),
            "--trim-filenames", "180",
            "--no-simulate",
            "--no-quiet",
            "--progress",
            "--print", "before_dl:__VD_TITLE__:%(title)s",
            "--print", "after_move:__VD_FILE__:%(filepath)s",
            "--progress-template",
            "download:[download] %(progress._percent_str)s at %(progress._speed_str)s ETA %(progress._eta_str)s",
            "--newline",
        ])
        if IS_WIN:
            cmd.append("--windows-filenames")

        cmd.append("--yes-playlist" if task.is_playlist else "--no-playlist")
        cmd.append(task.url)
        return cmd

    def fetch_playlist_items(
        self,
        task: VideoDownloadTask,
        cookies_mode: str,
        cookies_file_path: str,
        on_items: Callable[[list[str]], None],
        on_title: Callable[[str], None],
    ) -> None:
        """Быстрое получение списка видео плейлиста (вызывается только для плейлистов)."""
        if task.is_cancelled:
            return
        try:
            cmd = self.get_base_yt_dlp_args(task.url, cookies_mode, cookies_file_path) + [
                "--flat-playlist",
                "--print", "%(playlist_title)s|||%(title)s",
                task.url,
            ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=45,
                **get_subprocess_kwargs(),
            )
            stdout_text = decode_subprocess_bytes(proc.stdout or b"")
            if proc.returncode == 0 and stdout_text.strip():
                items: list[str] = []
                pl_title = ""
                for line in stdout_text.strip().splitlines():
                    if "|||" in line:
                        pt, t = line.split("|||", 1)
                        if not pl_title and pt and pt != "NA":
                            pl_title = pt
                        items.append(t)
                    else:
                        items.append(line)
                if pl_title:
                    on_title(f"[Плейлист] {pl_title}")
                elif items:
                    on_title(f"[Плейлист] {items[0]}")
                if items:
                    on_items(items)
        except Exception:
            pass

    def run_download(
        self,
        task: VideoDownloadTask,
        cookies_mode: str,
        cookies_file_path: str,
        on_title: Callable[[str], None],
        on_status: Callable[[str, str | None], None],
        on_progress: Callable[[float, str], None],
        on_log: Callable[[], None],
        on_done: Callable[[bool, ErrorDiagnosis | None], None],
        _allow_cookie_fallback: bool = True,
        _original_cookies_mode: str | None = None,
    ) -> None:
        """Запускает скачивание в одном процессе yt-dlp и затем постобработку."""
        if task.is_cancelled:
            return
        initial_cookies = _original_cookies_mode or cookies_mode
        run_lines: list[str] = []
        try:
            popen_kwargs: dict = {
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                **get_subprocess_kwargs(),
            }
            if not IS_WIN:
                popen_kwargs["start_new_session"] = True

            cmd = self.build_download_command(task, cookies_mode, cookies_file_path)
            process = subprocess.Popen(cmd, **popen_kwargs)
            task.process = process

            title_set = False
            cookie_error_seen = False
            assert process.stdout is not None

            for raw_bytes in iter(process.stdout.readline, b""):
                if task.is_cancelled:
                    terminate_process(process)
                    return

                raw_line = decode_subprocess_bytes(raw_bytes)
                clean_line = ANSI_ESCAPE_RE.sub("", raw_line).strip()
                if not clean_line:
                    continue

                run_lines.append(clean_line)
                low_line = clean_line.lower()

                if any(
                    err in low_line
                    for err in (
                        "could not find",
                        "could not copy",
                        "operation not permitted",
                        "failed to decrypt",
                        "dpapi",
                    )
                ) and ("cookie" in low_line or cookies_mode.lower() in low_line):
                    cookie_error_seen = True

                if clean_line.startswith("__VD_TITLE__:"):
                    raw_title = clean_line.split("__VD_TITLE__:", 1)[1].strip()
                    if raw_title and (not title_set or not task.is_playlist):
                        title_set = True
                        on_title(f"[Плейлист] {raw_title}" if task.is_playlist else raw_title)
                    continue

                if clean_line.startswith("__VD_FILE__:"):
                    fp = clean_line.split("__VD_FILE__:", 1)[1].strip().strip("\"'")
                    if fp and fp not in task.downloaded_files:
                        task.downloaded_files.append(fp)
                    continue

                if "Downloading" in clean_line and " of " in clean_line:
                    m = PLAYLIST_PROGRESS_RE.search(clean_line)
                    if m:
                        on_status(f"Видео {m.group(1)} из {m.group(2)}", None)

                if "[download]" in clean_line and "has already been downloaded" in clean_line:
                    m = ALREADY_DL_RE.search(clean_line)
                    if m:
                        fp = m.group(1).strip().strip("\"'")
                        if fp not in task.downloaded_files:
                            task.downloaded_files.append(fp)
                elif "[download] Destination:" in clean_line:
                    fp = clean_line.split("Destination:", 1)[1].strip().strip("\"'")
                    if fp.endswith((".mp4", ".mkv", ".mp3", ".wav", ".m4a", ".webm")):
                        if fp not in task.downloaded_files:
                            task.downloaded_files.append(fp)
                elif "Merging formats into" in clean_line:
                    on_status("Сборка файла...", None)
                    m = MERGING_RE.search(clean_line)
                    if m:
                        fp = m.group(1).strip().strip("\"'")
                        if fp not in task.downloaded_files:
                            task.downloaded_files.append(fp)
                elif "[ExtractAudio]" in clean_line:
                    on_status("Конвертация аудио...", None)

                if "[download]" in clean_line and "%" in clean_line:
                    m_pct = re.search(r"(\d+(?:\.\d+)?)\s*%", clean_line)
                    if m_pct:
                        try:
                            percent = float(m_pct.group(1))
                            progress = min(max(percent / 100.0, 0.0), 1.0)
                            task.progress = progress
                            on_progress(progress, f"{int(progress * 100)}%")
                        except ValueError:
                            pass

                if any(
                    k in clean_line
                    for k in ("[download]", "[ExtractAudio]", "Error", "WARNING", "ERROR")
                ):
                    task.add_log(clean_line[:160])
                    on_log()

            process.wait()
            if task.is_cancelled:
                return

            has_valid_file = any(
                os.path.exists(f) and os.path.getsize(f) > 10 * 1024
                for f in task.downloaded_files
            )

            # Автоматический повтор без cookies, если браузер недоступен/заблокирован
            if (
                process.returncode != 0
                and not has_valid_file
                and cookie_error_seen
                and _allow_cookie_fallback
                and cookies_mode in ALL_KNOWN_BROWSERS
            ):
                task.add_log(
                    f"Cookies из {cookies_mode} недоступны — автоматический повтор без cookies..."
                )
                on_log()
                self.run_download(
                    task,
                    "Выкл",
                    "",
                    on_title,
                    on_status,
                    on_progress,
                    on_log,
                    on_done,
                    _allow_cookie_fallback=False,
                    _original_cookies_mode=initial_cookies,
                )
                return

            if process.returncode == 0 or has_valid_file:
                if process.returncode != 0:
                    task.add_log(
                        f"Предупреждение: yt-dlp вернул код {process.returncode}, но файл сохранен."
                    )
                task.add_log("Скачивание завершено. Проверка формата...")
                on_log()
                self._post_process_files(task, on_status, on_progress, on_log)
                if not task.is_cancelled:
                    on_done(True, None)
            else:
                diagnosis = diagnose_download_error(run_lines + task.log, initial_cookies)
                task.last_error = diagnosis
                task.add_log(f"Причина: {diagnosis.title}. {diagnosis.hint}")
                on_log()
                on_done(False, diagnosis)
        except Exception as e:
            if not task.is_cancelled:
                diagnosis = ErrorDiagnosis(
                    title="Внутренняя ошибка запуска",
                    hint=f"{str(e)[:90]}",
                )
                task.last_error = diagnosis
                task.add_log(f"Критическая ошибка: {str(e)[:80]}")
                on_log()
                on_done(False, diagnosis)

    def _post_process_files(
        self,
        task: VideoDownloadTask,
        on_status: Callable[[str, str | None], None],
        on_progress: Callable[[float, str], None],
        on_log: Callable[[], None],
    ) -> None:
        if task.format_type != "video_audio":
            return

        for file_path in list(task.downloaded_files):
            if task.is_cancelled:
                return
            if not os.path.exists(file_path) or not file_path.lower().endswith(".mp4"):
                continue

            requires_conversion = False
            try:
                res = subprocess.run(
                    [self.binaries.ffmpeg_path, "-hide_banner", "-i", file_path],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                    **get_subprocess_kwargs(),
                )
                if AV1_STREAM_RE.search(res.stderr or ""):
                    requires_conversion = True
            except Exception:
                pass

            if not requires_conversion:
                continue

            task.status = "Конвертация..."
            on_status("Конвертация...", None)
            on_progress(1.0, "Конвертация")
            task.add_log(f"Конвертация AV1 -> H.264: {os.path.basename(file_path)}...")
            on_log()

            root, ext = os.path.splitext(file_path)
            out_file = f"{root}_pro{ext}"

            cmd = [
                self.binaries.ffmpeg_path,
                "-y",
                "-i", file_path,
                "-c:v", "libx264",
                "-crf", "18",
                "-preset", "medium",
            ]
            if task.mute_audio:
                cmd.append("-an")
            else:
                cmd.extend(["-c:a", "copy"])
            cmd.append(out_file)

            popen_kwargs: dict = {
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                **get_subprocess_kwargs(),
            }
            if not IS_WIN:
                popen_kwargs["start_new_session"] = True

            process = subprocess.Popen(cmd, **popen_kwargs)
            task.process = process

            assert process.stderr is not None
            for _ in process.stderr:
                if task.is_cancelled:
                    terminate_process(process)
                    if os.path.exists(out_file):
                        try:
                            os.remove(out_file)
                        except OSError:
                            pass
                    return

            process.wait()
            if not task.is_cancelled and process.returncode == 0 and os.path.exists(out_file):
                try:
                    os.replace(out_file, file_path)
                    task.add_log(f"Конвертация завершена: {os.path.basename(file_path)}")
                    on_log()
                except OSError as e:
                    task.add_log(f"Ошибка замены файла: {e}")
                    on_log()

import os
import re
import signal
import subprocess
from datetime import datetime
from typing import Callable

from app.binaries import BinaryManager
from app.constants import IS_WIN, get_subprocess_kwargs

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
PLAYLIST_PROGRESS_RE = re.compile(r"Downloading (?:video|item) (\d+) of (\d+)")
MERGING_RE = re.compile(r'Merging formats into\s+["\']?(.*?)["\']?$')
ALREADY_DL_RE = re.compile(r"\[download\]\s+(.*?)\s+has already been downloaded")
AV1_STREAM_RE = re.compile(r"Video:\s*av1\b", re.IGNORECASE)

BROWSER_MAP = {
    "Chrome": "chrome",
    "Safari": "safari",
    "Firefox": "firefox",
    "Edge": "edge",
    "Brave": "brave",
}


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

    def add_log(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log.append(f"[{timestamp}] {message}")
        # Ограничиваем размер лога в памяти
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

        if cookies_mode in BROWSER_MAP:
            args.extend(["--cookies-from-browser", BROWSER_MAP[cookies_mode]])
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
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
                **get_subprocess_kwargs(),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                items: list[str] = []
                pl_title = ""
                for line in proc.stdout.strip().splitlines():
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
        on_done: Callable[[bool], None],
        _allow_cookie_fallback: bool = True,
    ) -> None:
        """Запускает скачивание в одном процессе yt-dlp и затем постобработку."""
        if task.is_cancelled:
            return
        try:
            popen_kwargs: dict = {
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "bufsize": 1,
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

            for raw_line in process.stdout:
                if task.is_cancelled:
                    terminate_process(process)
                    return

                clean_line = ANSI_ESCAPE_RE.sub("", raw_line).strip()
                if not clean_line:
                    continue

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

                # Резервный парсинг путей на случай, если after_move не сработал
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
                    if "Sign in to confirm you" in clean_line:
                        task.add_log(
                            "Подсказка: выберите браузер с авторизованным YouTube в «Cookies» или файл cookies.txt."
                        )
                    elif "Operation not permitted" in clean_line or "Could not copy" in clean_line:
                        task.add_log(
                            "Подсказка: нет доступа к cookies браузера. Попробуйте другой браузер или файл cookies.txt."
                        )
                    on_log()

            process.wait()
            if task.is_cancelled:
                return

            has_valid_file = any(
                os.path.exists(f) and os.path.getsize(f) > 512 * 1024
                for f in task.downloaded_files
            )

            # Автоматический повтор без cookies, если браузер недоступен/заблокирован
            if (
                process.returncode != 0
                and not has_valid_file
                and cookie_error_seen
                and _allow_cookie_fallback
                and cookies_mode in BROWSER_MAP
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
                    on_done(True)
            else:
                task.add_log(f"Код ошибки: {process.returncode}")
                on_log()
                on_done(False)
        except Exception as e:
            if not task.is_cancelled:
                task.add_log(f"Критическая ошибка: {str(e)[:80]}")
                on_log()
                on_done(False)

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
                # Проверяем видеокодек напрямую через ffmpeg -i (без необходимости в ffprobe)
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

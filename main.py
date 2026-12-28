import traceback
from pathlib import Path

from app.constants import get_app_data_dir
from app.ui import VideoDownloaderApp


def _write_crash_log(tb_text: str) -> Path | None:
    try:
        log_path = get_app_data_dir() / "crash.log"
        log_path.write_text(tb_text, encoding="utf-8")
        return log_path
    except Exception:
        return None


def main() -> None:
    try:
        app = VideoDownloaderApp()
        app.mainloop()
    except Exception:
        tb = traceback.format_exc()
        log_path = _write_crash_log(tb)
        try:
            import tkinter as tk
            from tkinter import messagebox

            root = tk.Tk()
            root.withdraw()
            hint = f"\n\nЛог сохранён: {log_path}" if log_path else ""
            messagebox.showerror("Video Downloader — Ошибка запуска", f"{tb[-700:]}{hint}")
            root.destroy()
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()

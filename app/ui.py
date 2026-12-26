import os
import platform
import subprocess
import threading
import tkinter as tk
import urllib.parse
import webbrowser
from tkinter import filedialog, messagebox

import customtkinter as ctk

from app.binaries import BinaryManager
from app.config import (
    SUPPORTED_BROWSERS,
    AppConfig,
    check_browser_cookies_access,
)
from app.constants import (
    APP_AUTHOR,
    APP_NAME,
    APP_VERSION_DISPLAY,
    FONT_BOLD,
    FONT_MAIN,
    FONT_MONO,
    FONT_SMALL,
    GITHUB_REPO,
    IS_MAC,
    IS_WIN,
    MAC_BG,
    MAC_BLUE,
    MAC_BLUE_HOVER,
    MAC_BORDER,
    MAC_CONTROL,
    MAC_GREEN,
    MAC_HOVER,
    MAC_PANEL,
    MAC_RED,
    MAC_SCROLLBAR,
    MAC_SEP,
    MAC_TEXT_MAIN,
    MAC_TEXT_SUB,
    get_resource_path,
)
from app.downloader import DownloadEngine, VideoDownloadTask, terminate_process
from app.updater import (
    AppUpdateInfo,
    can_self_replace,
    check_app_update,
    download_and_apply_update,
)

THEME_LABEL_TO_MODE = {
    "Системная": "system",
    "Тёмная": "dark",
    "Светлая": "light",
}
THEME_MODE_TO_LABEL = {v: k for k, v in THEME_LABEL_TO_MODE.items()}


def sync_segmented_colors(seg: ctk.CTkSegmentedButton) -> None:
    """
    Гарантирует белый текст на синей активной кнопке и контрастный текст
    на неактивных кнопках в обеих темах (Светлой и Тёмной).
    """
    try:
        current = seg.get()
        buttons = getattr(seg, "_buttons_dict", {})
        for value, btn in buttons.items():
            if value == current:
                btn.configure(text_color="#FFFFFF")
            else:
                btn.configure(text_color=MAC_TEXT_MAIN)
    except Exception:
        pass


class MacPermissionDialog(ctk.CTkToplevel):
    """Минималистичное окно помощи, если macOS заблокировала доступ к cookies браузера."""

    def __init__(
        self,
        parent: "VideoDownloaderApp",
        browser_name: str,
        on_retry,
    ) -> None:
        super().__init__(parent)
        self.parent = parent
        self.on_retry = on_retry

        self.title("Доступ к cookies")
        self.resizable(False, False)
        self.configure(fg_color=MAC_BG)
        self.transient(parent)

        width, height = 360, 205
        self.update_idletasks()
        px = parent.winfo_x() + (parent.winfo_width() - width) // 2
        py = parent.winfo_y() + (parent.winfo_height() - height) // 2
        self.geometry(f"{width}x{height}+{max(px, 40)}+{max(py, 40)}")

        card = ctk.CTkFrame(
            self,
            fg_color=MAC_PANEL,
            corner_radius=12,
            border_width=1,
            border_color=MAC_BORDER,
        )
        card.pack(fill="both", expand=True, padx=12, pady=12)

        ctk.CTkLabel(
            card,
            text=f"macOS блокирует cookies {browser_name}",
            font=FONT_BOLD,
            text_color=MAC_TEXT_MAIN,
            anchor="w",
        ).pack(fill="x", padx=14, pady=(12, 4))

        ctk.CTkLabel(
            card,
            text=(
                "YouTube требует cookies браузера, но macOS скрыла их от приложения.\n"
                "Откройте настройки ниже, добавьте Video Downloader в «Доступ к диску» "
                "и перезапустите приложение (или выберите файл cookies.txt)."
            ),
            font=FONT_SMALL,
            text_color=MAC_TEXT_SUB,
            anchor="w",
            justify="left",
            wraplength=308,
        ).pack(fill="x", padx=14, pady=(0, 10))

        ctk.CTkButton(
            card,
            text="Открыть «Доступ к диску» в macOS",
            height=30,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_BLUE,
            hover_color=MAC_BLUE_HOVER,
            text_color="#FFFFFF",
            command=self._open_macos_privacy,
        ).pack(fill="x", padx=14, pady=(0, 6))

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=14, pady=(0, 12))

        ctk.CTkButton(
            btn_row,
            text="Выбрать cookies.txt",
            height=28,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_CONTROL,
            hover_color=MAC_HOVER,
            text_color=MAC_TEXT_MAIN,
            command=self._pick_cookies_file,
        ).pack(side="left", fill="x", expand=True)

        ctk.CTkButton(
            btn_row,
            text="Повторить",
            height=28,
            width=90,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_CONTROL,
            hover_color=MAC_HOVER,
            text_color=MAC_TEXT_MAIN,
            command=self._retry,
        ).pack(side="right", padx=(8, 0))

        self.after(50, self._safe_grab)
        self.focus_force()

    def _safe_grab(self) -> None:
        try:
            if self.winfo_exists():
                self.grab_set()
        except tk.TclError:
            pass

    def _open_macos_privacy(self) -> None:
        try:
            subprocess.Popen([
                "open",
                "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles",
            ])
        except Exception:
            pass

    def _pick_cookies_file(self) -> None:
        self.destroy()
        self.parent.cookies_menu.set("Файл...")
        self.parent.on_cookies_mode_change("Файл...")
        if self.parent.cookies_mode == "Файл...":
            self.on_retry()

    def _retry(self) -> None:
        self.destroy()
        self.on_retry()


class UpdateDialog(ctk.CTkToplevel):
    """Минималистичное окно обновления в стиле приложения."""

    def __init__(
        self,
        parent: "VideoDownloaderApp",
        info: AppUpdateInfo,
        on_restart_required,
    ) -> None:
        super().__init__(parent)
        self.parent = parent
        self.info = info
        self.on_restart_required = on_restart_required
        self._downloading = False

        self.title("Обновление")
        self.resizable(False, False)
        self.configure(fg_color=MAC_BG)
        self.transient(parent)

        width, height = 340, 155
        self.update_idletasks()
        px = parent.winfo_x() + (parent.winfo_width() - width) // 2
        py = parent.winfo_y() + (parent.winfo_height() - height) // 2
        self.geometry(f"{width}x{height}+{max(px, 40)}+{max(py, 40)}")

        card = ctk.CTkFrame(
            self,
            fg_color=MAC_PANEL,
            corner_radius=12,
            border_width=1,
            border_color=MAC_BORDER,
        )
        card.pack(fill="both", expand=True, padx=12, pady=12)

        self.title_lbl = ctk.CTkLabel(
            card,
            text=f"Доступно обновление v{info.version}",
            font=FONT_BOLD,
            text_color=MAC_TEXT_MAIN,
            anchor="w",
        )
        self.title_lbl.pack(fill="x", padx=14, pady=(12, 2))

        self.sub_lbl = ctk.CTkLabel(
            card,
            text=f"Текущая версия: {APP_VERSION_DISPLAY}",
            font=FONT_SMALL,
            text_color=MAC_TEXT_SUB,
            anchor="w",
        )
        self.sub_lbl.pack(fill="x", padx=14, pady=(0, 8))

        self.progress = ctk.CTkProgressBar(
            card,
            fg_color=MAC_CONTROL,
            progress_color=MAC_BLUE,
            height=4,
            corner_radius=2,
        )
        self.progress.set(0)

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(side="bottom", fill="x", padx=14, pady=(6, 12))

        self.later_btn = ctk.CTkButton(
            btn_row,
            text="Позже",
            height=30,
            width=84,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_CONTROL,
            hover_color=MAC_HOVER,
            text_color=MAC_TEXT_MAIN,
            command=self.destroy,
        )
        self.later_btn.pack(side="left")

        btn_text = (
            "Обновить и перезапустить"
            if (info.asset_url and can_self_replace())
            else "Скачать обновление"
        )
        self.update_btn = ctk.CTkButton(
            btn_row,
            text=btn_text,
            height=30,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_BLUE,
            hover_color=MAC_BLUE_HOVER,
            text_color="#FFFFFF",
            command=self._start_update,
        )
        self.update_btn.pack(side="right", fill="x", expand=True, padx=(8, 0))

        self.after(50, self._safe_grab)
        self.focus_force()

    def _safe_grab(self) -> None:
        try:
            if self.winfo_exists():
                self.grab_set()
        except tk.TclError:
            pass

    def _start_update(self) -> None:
        if self._downloading:
            return
        self._downloading = True
        self.update_btn.configure(state="disabled", text="Загрузка...")
        self.later_btn.configure(state="disabled")
        self.progress.pack(fill="x", padx=14, pady=(0, 6))

        def _worker() -> None:
            try:
                need_exit, msg = download_and_apply_update(
                    self.info,
                    progress_cb=lambda f: self.after(0, lambda v=f: self._set_progress(v)),
                )
                if need_exit:
                    self.after(0, lambda: self.sub_lbl.configure(text=msg))
                    self.after(300, self.on_restart_required)
                else:
                    self.after(0, self.destroy)
            except Exception as e:
                self.after(0, lambda err=str(e): self._on_error(err))

        threading.Thread(target=_worker, daemon=True).start()

    def _set_progress(self, value: float) -> None:
        if self.winfo_exists():
            self.progress.set(value)
            self.sub_lbl.configure(text=f"Загрузка обновления... {int(value * 100)}%")

    def _on_error(self, err: str) -> None:
        if not self.winfo_exists():
            return
        self._downloading = False
        self.sub_lbl.configure(text=f"Ошибка: {err[:48]}", text_color=MAC_RED)
        self.update_btn.configure(state="normal", text="Повторить")
        self.later_btn.configure(state="normal")


class SettingsDialog(ctk.CTkToplevel):
    """Окно «Настройки и О приложении»."""

    def __init__(self, parent: "VideoDownloaderApp") -> None:
        super().__init__(parent)
        self.parent = parent
        self._checking = False

        self.title("Настройки")
        self.resizable(False, False)
        self.configure(fg_color=MAC_BG)
        self.transient(parent)

        width, height = 350, 358
        self.update_idletasks()
        px = parent.winfo_x() + (parent.winfo_width() - width) // 2
        py = parent.winfo_y() + (parent.winfo_height() - height) // 2
        self.geometry(f"{width}x{height}+{max(px, 40)}+{max(py, 40)}")

        # Секция: Тема оформления
        theme_card = ctk.CTkFrame(
            self, fg_color=MAC_PANEL, corner_radius=12, border_width=1, border_color=MAC_BORDER
        )
        theme_card.pack(fill="x", padx=14, pady=(14, 8))

        ctk.CTkLabel(
            theme_card,
            text="Тема оформления",
            font=FONT_BOLD,
            text_color=MAC_TEXT_MAIN,
            anchor="w",
        ).pack(fill="x", padx=12, pady=(10, 6))

        current_mode = str(parent.config_store.get("theme", "system"))
        current_label = THEME_MODE_TO_LABEL.get(current_mode, "Системная")

        self.theme_seg = ctk.CTkSegmentedButton(
            theme_card,
            values=["Системная", "Тёмная", "Светлая"],
            font=FONT_SMALL,
            fg_color=MAC_CONTROL,
            selected_color=MAC_BLUE,
            selected_hover_color=MAC_BLUE_HOVER,
            unselected_color=MAC_CONTROL,
            unselected_hover_color=MAC_HOVER,
            text_color=MAC_TEXT_MAIN,
            command=self._on_theme_change,
        )
        self.theme_seg.set(current_label)
        self.theme_seg.pack(fill="x", padx=12, pady=(0, 12))
        sync_segmented_colors(self.theme_seg)

        # Секция: Обновления всех компонентов и приложения
        upd_card = ctk.CTkFrame(
            self, fg_color=MAC_PANEL, corner_radius=12, border_width=1, border_color=MAC_BORDER
        )
        upd_card.pack(fill="x", padx=14, pady=(0, 8))

        self.check_btn = ctk.CTkButton(
            upd_card,
            text="Проверить обновления",
            height=32,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_BLUE,
            hover_color=MAC_BLUE_HOVER,
            text_color="#FFFFFF",
            command=self._check_all_updates,
        )
        self.check_btn.pack(fill="x", padx=12, pady=(12, 6))

        self.status_lbl = ctk.CTkLabel(
            upd_card,
            text="Проверяет приложение, yt-dlp, FFmpeg и JS-рантайм",
            font=FONT_SMALL,
            text_color=MAC_TEXT_SUB,
            anchor="w",
            justify="left",
            wraplength=296,
        )
        self.status_lbl.pack(fill="x", padx=12, pady=(0, 10))

        # Секция: О приложении (автор, версия 3.0 и кнопка баг-репорта)
        about_frame = ctk.CTkFrame(self, fg_color="transparent")
        about_frame.pack(side="bottom", fill="x", padx=16, pady=(4, 12))

        ctk.CTkLabel(
            about_frame,
            text=f"{APP_NAME}  •  Версия {APP_VERSION_DISPLAY}",
            font=FONT_BOLD,
            text_color=MAC_TEXT_MAIN,
        ).pack()

        ctk.CTkLabel(
            about_frame,
            text=f"Идея и контроль: {APP_AUTHOR}",
            font=FONT_SMALL,
            text_color=MAC_TEXT_SUB,
        ).pack(pady=(2, 6))

        ctk.CTkButton(
            about_frame,
            text="Сообщить об ошибке (GitHub)",
            height=26,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color="transparent",
            hover_color=MAC_HOVER,
            text_color=MAC_BLUE,
            command=self._open_bug_report,
        ).pack()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda e: self._on_close())
        self.focus_force()

    def _open_bug_report(self) -> None:
        if not GITHUB_REPO or "/" not in GITHUB_REPO:
            messagebox.showinfo(
                APP_NAME,
                "Адрес GitHub-репозитория ещё не указан в app/constants.py (GITHUB_REPO).",
            )
            return
        os_info = f"{platform.system()} {platform.release()} ({platform.machine()})"
        body = (
            f"### Что произошло?\n\n\n"
            f"### Информация о системе\n"
            f"- **ОС:** {os_info}\n"
            f"- **Версия приложения:** {APP_VERSION_DISPLAY}\n"
        )
        params = urllib.parse.urlencode({"template": "bug_report.md", "body": body})
        webbrowser.open(f"https://github.com/{GITHUB_REPO}/issues/new?{params}")

    def _on_close(self) -> None:
        self.parent._settings_dialog = None
        self.destroy()

    def _on_theme_change(self, label: str) -> None:
        mode = THEME_LABEL_TO_MODE.get(label, "system")
        self.parent.apply_theme(mode)
        sync_segmented_colors(self.theme_seg)

    def _set_status(self, text: str, color=MAC_TEXT_SUB) -> None:
        if self.winfo_exists():
            self.status_lbl.configure(text=text, text_color=color)

    def _check_all_updates(self) -> None:
        if self._checking:
            return
        self._checking = True
        self.check_btn.configure(state="disabled", text="Проверка...")
        self._set_status("Проверка компонентов и новой версии...")

        def _worker() -> None:
            lines = self.parent.binaries.check_and_update_all_components(
                self.parent.config_store,
                status_cb=lambda s: self.after(0, lambda msg=s: self._set_status(msg)),
            )
            self.after(0, lambda: self._set_status("Проверка версии приложения..."))
            app_update = check_app_update()
            if app_update:
                lines.insert(0, f"Приложение: доступна v{app_update.version}")
            else:
                lines.insert(0, f"Приложение: актуально (v{APP_VERSION_DISPLAY})")

            result_text = "\n".join(lines)

            def _finish() -> None:
                self._checking = False
                if self.winfo_exists():
                    self.check_btn.configure(state="normal", text="Проверить обновления")
                    self._set_status(result_text, MAC_TEXT_MAIN)
                if app_update:
                    self.parent._show_update_dialog(app_update)

            self.after(0, _finish)

        threading.Thread(target=_worker, daemon=True).start()


class VideoDownloaderApp(ctk.CTk):
    def __init__(self) -> None:
        self.config_store = AppConfig()
        saved_theme = str(self.config_store.get("theme", "system"))
        ctk.set_appearance_mode(saved_theme if saved_theme in ("system", "dark", "light") else "system")

        super().__init__()

        self.title(APP_NAME)
        # Точные исходные размеры окна
        self.geometry("420x600")
        self.minsize(400, 500)
        self.configure(fg_color=MAC_BG)
        self._apply_app_icon()

        self.binaries = BinaryManager()
        self.engine = DownloadEngine(self.binaries)

        self.tasks: dict[int, VideoDownloadTask] = {}
        self._next_task_id = 0
        self._components_ready = False
        self._settings_dialog: SettingsDialog | None = None

        self.download_dir: str = str(self.config_store.get("download_dir"))
        self.cookies_mode: str = str(self.config_store.get("cookies_mode", "Выкл"))
        self.cookies_file_path: str = str(self.config_store.get("cookies_file_path", ""))
        self.auto_download_var = tk.BooleanVar(
            value=bool(self.config_store.get("auto_download", True))
        )

        self.create_download_dir(self.download_dir)
        self.setup_menu()
        self.setup_ui()
        self.bind_hotkeys()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # Проверка компонентов и фоновые обновления
        self.after(150, self._startup_checks)

    def _apply_app_icon(self) -> None:
        """Устанавливает объёмную иконку цветочка ✿ под текущую тему (Светлая / Тёмная)."""
        try:
            is_dark = ctk.get_appearance_mode().lower() == "dark"
            if IS_WIN:
                ico_name = "assets/icon.ico" if is_dark else "assets/icon_light.ico"
                ico_path = get_resource_path(ico_name)
                if ico_path.is_file():
                    self.iconbitmap(str(ico_path))
            png_name = "assets/icon_dark.png" if is_dark else "assets/icon_light.png"
            png_path = get_resource_path(png_name)
            if not png_path.is_file():
                png_path = get_resource_path("assets/icon.png")
            if png_path.is_file():
                self._app_icon = tk.PhotoImage(file=str(png_path))
                self.iconphoto(True, self._app_icon)
        except Exception:
            pass

    # --- Верхнее системное меню (Настройки / О приложении) ---

    def setup_menu(self) -> None:
        menubar = tk.Menu(self)
        if IS_MAC:
            app_menu = tk.Menu(menubar, name="apple", tearoff=0)
            app_menu.add_command(
                label=f"О приложении {APP_NAME}",
                command=self.open_settings,
            )
            app_menu.add_separator()
            app_menu.add_command(
                label="Настройки...",
                accelerator="Command+,",
                command=self.open_settings,
            )
            menubar.add_cascade(menu=app_menu)
            try:
                self.createcommand("tk::mac::ShowPreferences", self.open_settings)
                self.createcommand("tk::mac::ShowAbout", self.open_settings)
            except Exception:
                pass
        else:
            app_menu = tk.Menu(menubar, tearoff=0)
            app_menu.add_command(
                label="Настройки...",
                accelerator="Ctrl+,",
                command=self.open_settings,
            )
            app_menu.add_separator()
            app_menu.add_command(
                label=f"О приложении ({APP_VERSION_DISPLAY})",
                command=self.open_settings,
            )
            menubar.add_cascade(label=APP_NAME, menu=app_menu)

        self.configure(menu=menubar)

    def open_settings(self, event=None) -> None:
        if self._settings_dialog and self._settings_dialog.winfo_exists():
            self._settings_dialog.focus_force()
            self._settings_dialog.lift()
            return
        self._settings_dialog = SettingsDialog(self)

    def apply_theme(self, mode: str) -> None:
        if mode not in ("system", "dark", "light"):
            mode = "system"
        self.config_store.set("theme", mode)
        ctk.set_appearance_mode(mode)
        self.after(20, self._refresh_segmented_buttons)
        self.after(30, self._apply_app_icon)

    def _refresh_segmented_buttons(self) -> None:
        sync_segmented_colors(self.quality_seg)
        sync_segmented_colors(self.audio_seg)
        if self._settings_dialog and self._settings_dialog.winfo_exists():
            sync_segmented_colors(self._settings_dialog.theme_seg)

    # --- Безопасное обновление UI из фоновых потоков ---

    def _safe_config(self, widget, **kwargs) -> None:
        def _apply() -> None:
            try:
                if widget.winfo_exists():
                    widget.configure(**kwargs)
            except Exception:
                pass
        self.after(0, _apply)

    def _safe_set(self, widget, value) -> None:
        def _apply() -> None:
            try:
                if widget.winfo_exists():
                    widget.set(value)
            except Exception:
                pass
        self.after(0, _apply)

    def _on_close(self) -> None:
        for task in list(self.tasks.values()):
            task.is_cancelled = True
            if task.process:
                terminate_process(task.process)
        self.destroy()

    # --- Первичная установка компонентов и фоновые обновления ---

    def _startup_checks(self) -> None:
        missing = self.binaries.missing_components()
        if missing:
            self._show_setup_banner(f"Первичная установка: {', '.join(missing)}...")
            threading.Thread(target=self._install_components_worker, daemon=True).start()
        else:
            self._components_ready = True
            self._start_background_updates()

    def _show_setup_banner(self, text: str) -> None:
        self.setup_label.configure(text=text, text_color=MAC_TEXT_MAIN)
        self.setup_progress.set(0)
        if not self.setup_banner.winfo_ismapped():
            self.setup_banner.pack(
                side="top", fill="x", padx=16, pady=(0, 8), before=self.separator
            )

    def _hide_setup_banner(self) -> None:
        if self.setup_banner.winfo_ismapped():
            self.setup_banner.pack_forget()

    def _install_components_worker(self) -> None:
        def _on_progress(text: str, frac: float) -> None:
            self._safe_config(self.setup_label, text=text)
            self._safe_set(self.setup_progress, frac)

        errors = self.binaries.install_missing(progress_cb=_on_progress)
        self._components_ready = self.binaries.has_working_components()

        if errors and not self._components_ready:
            err_msg = "; ".join(errors)
            self._safe_config(
                self.setup_label,
                text=f"Ошибка установки: {err_msg[:58]}",
                text_color=MAC_RED,
            )
        else:
            self.after(500, self._hide_setup_banner)
            self.after(600, self._start_background_updates)

    def _start_background_updates(self) -> None:
        def _worker() -> None:
            # 1. Тихое обновление yt-dlp (без перезапуска)
            self.binaries.update_yt_dlp_silently(self.config_store)
            # 2. Проверка новой версии самого приложения на GitHub Releases
            update_info = check_app_update()
            if update_info:
                self.after(0, lambda info=update_info: self._show_update_dialog(info))

        threading.Thread(target=_worker, daemon=True).start()

    def _show_update_dialog(self, info: AppUpdateInfo) -> None:
        if not self.winfo_exists():
            return
        UpdateDialog(self, info, on_restart_required=self._on_close)

    # --- Файловая система и горячие клавиши ---

    def create_download_dir(self, directory: str | None = None) -> None:
        target = directory or self.download_dir
        try:
            os.makedirs(target, exist_ok=True)
        except Exception as e:
            messagebox.showerror("Ошибка", f"Не удалось создать папку: {e}")

    def bind_hotkeys(self) -> None:
        mod = "Command" if IS_MAC else "Control"
        self.bind_all(f"<{mod}-Key>", self.handle_command_hotkey)
        self.bind_all(f"<{mod}-comma>", self.open_settings)
        self.url_entry.bind(f"<{mod}-Key>", self.handle_command_hotkey)
        if hasattr(self.url_entry, "_entry"):
            self.url_entry._entry.bind(f"<{mod}-Key>", self.handle_command_hotkey)

    def select_all_url(self, event=None):
        self.url_entry.focus_set()
        try:
            self.url_entry.select_range(0, "end")
        except Exception:
            pass
        if hasattr(self.url_entry, "_entry"):
            try:
                self.url_entry._entry.select_range(0, "end")
                self.url_entry._entry.icursor("end")
            except Exception:
                pass
        return "break"

    def handle_command_hotkey(self, event):
        char = getattr(event, "char", "")
        keysym = getattr(event, "keysym", "").lower()

        if char in ("v", "V", "м", "М") or keysym in ("v", "cyrillic_em"):
            return self.paste_url()

        if char in ("a", "A", "ф", "Ф", "\x01") or keysym in ("a", "cyrillic_ef", "ef"):
            return self.select_all_url(event)

    def paste_url(self):
        try:
            clip = self.clipboard_get()
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, clip.strip())
        except Exception:
            pass
        return "break"

    # --- Настройки UI ---

    def on_cookies_mode_change(self, choice: str) -> None:
        if choice == "Файл...":
            file_path = filedialog.askopenfilename(
                title="Выберите файл cookies.txt",
                filetypes=[("Cookies files", "*.txt"), ("All files", "*.*")],
            )
            if file_path:
                self.cookies_file_path = file_path
                self.cookies_mode = "Файл..."
                self.config_store.set("cookies_file_path", file_path, save=False)
                self.config_store.set("cookies_mode", self.cookies_mode)
                self._update_cookies_file_caption()
            else:
                self.cookies_menu.set(self.cookies_mode)
            return

        self.cookies_mode = choice
        self.config_store.set("cookies_mode", self.cookies_mode)
        self._update_cookies_file_caption()

    def _update_cookies_file_caption(self) -> None:
        if self.cookies_mode == "Файл..." and self.cookies_file_path:
            name = os.path.basename(self.cookies_file_path)
            self.cookies_file_label.configure(text=f"Файл cookies: {name[:36]}")
            if not self.cookies_file_label.winfo_ismapped():
                self.cookies_file_label.pack(
                    side="top", fill="x", padx=16, pady=(0, 6), before=self.separator
                )
        else:
            if self.cookies_file_label.winfo_ismapped():
                self.cookies_file_label.pack_forget()

    def select_video_mode(self) -> None:
        self.format_var.set("Видео")
        self.video_btn.configure(fg_color=MAC_BLUE, hover_color=MAC_BLUE_HOVER, text_color="#FFFFFF")
        self.audio_seg.set("")
        sync_segmented_colors(self.audio_seg)
        self.quality_seg.configure(state="normal")
        sync_segmented_colors(self.quality_seg)
        self.mute_btn.configure(state="normal")
        self._update_mute_btn_visual()

    def on_quality_select(self, _value: str) -> None:
        sync_segmented_colors(self.quality_seg)

    def on_audio_format_select(self, value: str) -> None:
        if not value:
            self.select_video_mode()
            return
        self.format_var.set(value)
        self.video_btn.configure(fg_color=MAC_CONTROL, hover_color=MAC_HOVER, text_color=MAC_TEXT_MAIN)
        self.quality_seg.configure(state="disabled")
        self.mute_btn.configure(state="disabled", fg_color=MAC_CONTROL, text_color=MAC_TEXT_MAIN)
        sync_segmented_colors(self.audio_seg)

    def toggle_mute(self) -> None:
        if self.format_var.get() != "Видео":
            return
        self.mute_var.set(not self.mute_var.get())
        self._update_mute_btn_visual()

    def _update_mute_btn_visual(self) -> None:
        active = self.format_var.get() == "Видео" and self.mute_var.get()
        self.mute_btn.configure(
            fg_color=MAC_BLUE if active else MAC_CONTROL,
            hover_color=MAC_BLUE_HOVER if active else MAC_HOVER,
            text_color="#FFFFFF" if active else MAC_TEXT_MAIN,
        )

    def toggle_playlist_mode(self) -> None:
        self.playlist_var.set(not self.playlist_var.get())
        self._update_playlist_btn_visual()

    def _update_playlist_btn_visual(self) -> None:
        active = self.playlist_var.get()
        self.playlist_btn.configure(
            fg_color=MAC_BLUE if active else MAC_CONTROL,
            hover_color=MAC_BLUE_HOVER if active else MAC_HOVER,
            text_color="#FFFFFF" if active else MAC_TEXT_MAIN,
        )

    def toggle_auto_download(self) -> None:
        new_state = not self.auto_download_var.get()
        self.auto_download_var.set(new_state)
        self.config_store.set("auto_download", new_state)
        self._update_auto_download_btn_visual()

    def _update_auto_download_btn_visual(self) -> None:
        active = self.auto_download_var.get()
        self.auto_download_btn.configure(
            fg_color=MAC_BLUE if active else MAC_CONTROL,
            hover_color=MAC_BLUE_HOVER if active else MAC_HOVER,
            text_color="#FFFFFF" if active else MAC_TEXT_MAIN,
        )

    def choose_folder(self) -> None:
        folder = filedialog.askdirectory(
            title="Выберите папку для загрузок", initialdir=self.download_dir
        )
        if folder:
            self.download_dir = folder
            self.config_store.set("download_dir", folder)
            self.create_download_dir(self.download_dir)

    # --- Построение интерфейса ---

    def setup_ui(self) -> None:
        top_frame = ctk.CTkFrame(self, fg_color="transparent")
        top_frame.pack(side="top", fill="x", padx=16, pady=(16, 10))

        self.url_entry = ctk.CTkEntry(
            top_frame,
            placeholder_text="Ссылка на видео или плейлист...",
            height=38,
            corner_radius=10,
            fg_color=MAC_PANEL,
            border_width=1,
            border_color=MAC_BORDER,
            font=FONT_MAIN,
            text_color=MAC_TEXT_MAIN,
            placeholder_text_color=MAC_TEXT_SUB,
        )
        self.url_entry.pack(side="left", fill="x", expand=True)
        self.url_entry.bind("<Return>", lambda e: self.add_task())

        add_btn = ctk.CTkButton(
            top_frame,
            text="+",
            width=38,
            height=38,
            corner_radius=10,
            fg_color=MAC_BLUE,
            hover_color=MAC_BLUE_HOVER,
            font=("Arial", 22),
            text_color="#FFFFFF",
            anchor="center",
            command=self.add_task,
        )
        add_btn.pack(side="left", padx=(8, 0))

        # Двухколоночная структура настроек
        settings_frame = ctk.CTkFrame(self, fg_color="transparent")
        settings_frame.pack(side="top", fill="x", padx=16, pady=(0, 10))

        left_col = ctk.CTkFrame(settings_frame, fg_color="transparent")
        left_col.pack(side="left", fill="both", expand=True, padx=(0, 6))

        right_col = ctk.CTkFrame(settings_frame, fg_color="transparent")
        right_col.pack(side="right", fill="both", expand=True, padx=(6, 0))

        self.format_var = tk.StringVar(value="Видео")

        # Левая колонка (Видео)
        self.video_btn = ctk.CTkButton(
            left_col,
            text="Видео",
            height=28,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_BLUE,
            hover_color=MAC_BLUE_HOVER,
            text_color="#FFFFFF",
            command=self.select_video_mode,
        )
        self.video_btn.pack(fill="x", pady=(0, 6))

        video_subrow = ctk.CTkFrame(left_col, fg_color="transparent")
        video_subrow.pack(fill="x")

        self.quality_var = tk.StringVar(value="1080p")
        self.quality_seg = ctk.CTkSegmentedButton(
            video_subrow,
            values=["Max", "1080p", "720p"],
            variable=self.quality_var,
            font=FONT_SMALL,
            fg_color=MAC_CONTROL,
            selected_color=MAC_BLUE,
            selected_hover_color=MAC_BLUE_HOVER,
            unselected_color=MAC_CONTROL,
            unselected_hover_color=MAC_HOVER,
            text_color=MAC_TEXT_MAIN,
            command=self.on_quality_select,
        )
        self.quality_seg.pack(side="left", fill="x", expand=True)
        sync_segmented_colors(self.quality_seg)

        self.mute_var = tk.BooleanVar(value=False)
        self.mute_btn = ctk.CTkButton(
            video_subrow,
            text="🔇",
            width=32,
            height=28,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_CONTROL,
            hover_color=MAC_HOVER,
            text_color=MAC_TEXT_MAIN,
            command=self.toggle_mute,
        )
        self.mute_btn.pack(side="left", padx=(6, 0))

        # Правая колонка (Аудио и утилиты)
        self.audio_seg = ctk.CTkSegmentedButton(
            right_col,
            values=["MP3", "WAV"],
            height=28,
            font=FONT_SMALL,
            fg_color=MAC_CONTROL,
            selected_color=MAC_BLUE,
            selected_hover_color=MAC_BLUE_HOVER,
            unselected_color=MAC_CONTROL,
            unselected_hover_color=MAC_HOVER,
            text_color=MAC_TEXT_MAIN,
            command=self.on_audio_format_select,
        )
        self.audio_seg.pack(fill="x", pady=(0, 6))
        self.audio_seg.set("")
        sync_segmented_colors(self.audio_seg)

        audio_subrow = ctk.CTkFrame(right_col, fg_color="transparent")
        audio_subrow.pack(fill="x")

        self.playlist_var = tk.BooleanVar(value=False)
        self.playlist_btn = ctk.CTkButton(
            audio_subrow,
            text="Плейлист",
            height=28,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_CONTROL,
            hover_color=MAC_HOVER,
            text_color=MAC_TEXT_MAIN,
            command=self.toggle_playlist_mode,
        )
        self.playlist_btn.pack(side="left", fill="x", expand=True)

        folder_btn = ctk.CTkButton(
            audio_subrow,
            text="📁",
            width=32,
            height=28,
            corner_radius=8,
            fg_color=MAC_CONTROL,
            hover_color=MAC_HOVER,
            text_color=MAC_BLUE,
            font=("Arial", 14),
            command=self.choose_folder,
        )
        folder_btn.pack(side="left", padx=(6, 0))

        self._update_playlist_btn_visual()

        # Строка Cookies + кнопка Автозагрузка
        cookies_frame = ctk.CTkFrame(self, fg_color="transparent")
        cookies_frame.pack(side="top", fill="x", padx=16, pady=(0, 8))

        cookies_label = ctk.CTkLabel(
            cookies_frame,
            text="Cookies (YouTube):",
            text_color=MAC_TEXT_SUB,
            font=FONT_SMALL,
        )
        cookies_label.pack(side="left", padx=(0, 8))

        self.cookies_menu = ctk.CTkOptionMenu(
            cookies_frame,
            values=["Chrome", "Safari", "Firefox", "Edge", "Brave", "Файл...", "Выкл"],
            height=26,
            width=120,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_CONTROL,
            button_color=MAC_HOVER,
            button_hover_color=MAC_BLUE,
            dropdown_fg_color=MAC_PANEL,
            dropdown_hover_color=MAC_BLUE,
            text_color=MAC_TEXT_MAIN,
            command=self.on_cookies_mode_change,
        )
        self.cookies_menu.set(self.cookies_mode)
        self.cookies_menu.pack(side="left")

        self.auto_download_btn = ctk.CTkButton(
            cookies_frame,
            text="Автозагрузка",
            height=26,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_BLUE,
            hover_color=MAC_BLUE_HOVER,
            text_color="#FFFFFF",
            command=self.toggle_auto_download,
        )
        self.auto_download_btn.pack(side="right", fill="x", expand=True, padx=(8, 0))
        self._update_auto_download_btn_visual()

        # Скрытая подпись для выбранного файла cookies.txt
        self.cookies_file_label = ctk.CTkLabel(
            self, text="", text_color=MAC_TEXT_SUB, font=FONT_SMALL, anchor="w"
        )

        # Скрытый баннер первичной установки компонентов
        self.setup_banner = ctk.CTkFrame(
            self, fg_color=MAC_PANEL, corner_radius=10, border_width=1, border_color=MAC_BORDER
        )
        self.setup_label = ctk.CTkLabel(
            self.setup_banner,
            text="Проверка компонентов...",
            text_color=MAC_TEXT_MAIN,
            font=FONT_SMALL,
            anchor="w",
        )
        self.setup_label.pack(fill="x", padx=12, pady=(8, 4))
        self.setup_progress = ctk.CTkProgressBar(
            self.setup_banner,
            fg_color=MAC_CONTROL,
            progress_color=MAC_BLUE,
            height=4,
            corner_radius=2,
        )
        self.setup_progress.pack(fill="x", padx=12, pady=(0, 10))
        self.setup_progress.set(0)

        self.separator = ctk.CTkFrame(self, height=1, fg_color=MAC_SEP)
        self.separator.pack(fill="x", padx=16, pady=(4, 0))

        self._update_cookies_file_caption()

        self.tasks_container = ctk.CTkScrollableFrame(
            self, fg_color="transparent", label_text="", scrollbar_button_color=MAC_SCROLLBAR
        )
        self.tasks_container.pack(side="top", fill="both", expand=True, padx=6, pady=(2, 6))

        self.empty_label = ctk.CTkLabel(
            self.tasks_container,
            text="Список загрузок пуст",
            text_color=MAC_TEXT_SUB,
            font=FONT_MAIN,
        )
        self.empty_label.pack(pady=40)

    def _bind_main_scroll(self, widget, exclude_widgets=None) -> None:
        if exclude_widgets and widget in exclude_widgets:
            return
        if isinstance(widget, (ctk.CTkScrollableFrame, ctk.CTkTextbox, tk.Text)):
            return

        def _on_mousewheel(event) -> None:
            try:
                canvas = self.tasks_container._parent_canvas
                yview = canvas.yview()
                delta = event.delta if IS_MAC else (event.delta / 120.0)
                if delta > 0:
                    step = -max(1, int(round(delta))) if abs(delta) >= 1 else -1
                elif delta < 0:
                    step = max(1, int(round(abs(delta)))) if abs(delta) >= 1 else 1
                else:
                    return
                if (step < 0 and yview[0] <= 0.001) or (step > 0 and yview[1] >= 0.999):
                    return
                canvas.yview_scroll(step, "units")
            except Exception:
                pass

        widget.bind("<MouseWheel>", _on_mousewheel, add="+")
        if not IS_MAC and not IS_WIN:
            widget.bind(
                "<Button-4>",
                lambda e: self.tasks_container._parent_canvas.yview_scroll(-1, "units"),
                add="+",
            )
            widget.bind(
                "<Button-5>",
                lambda e: self.tasks_container._parent_canvas.yview_scroll(1, "units"),
                add="+",
            )

        for child in widget.winfo_children():
            self._bind_main_scroll(child, exclude_widgets)

    # --- Управление задачами ---

    def add_task(self) -> None:
        url = self.url_entry.get().strip()
        if not url:
            self.focus()
            return

        if not url.startswith(("http://", "https://")):
            url = "https://" + url

        fmt = self.format_var.get()
        format_type = {"Видео": "video_audio", "MP3": "audio_mp3", "WAV": "audio_wav"}[fmt]

        task_id = self._next_task_id
        self._next_task_id += 1

        task = VideoDownloadTask(
            task_id=task_id,
            url=url,
            format_type=format_type,
            quality=self.quality_var.get(),
            is_playlist=self.playlist_var.get(),
            mute_audio=self.mute_var.get(),
            download_dir=self.download_dir,
        )
        self.tasks[task_id] = task
        self.create_task_card(task)

        self.url_entry.delete(0, "end")
        self.focus()

        if self.empty_label.winfo_ismapped():
            self.empty_label.pack_forget()

        if self.auto_download_var.get() and self._components_ready:
            self.start_task(task_id)

    def create_task_card(self, task: VideoDownloadTask) -> None:
        card = ctk.CTkFrame(
            self.tasks_container,
            fg_color=MAC_PANEL,
            corner_radius=12,
            border_width=1,
            border_color=MAC_BORDER,
        )
        card.pack(fill="x", padx=8, pady=(0, 10))

        header = ctk.CTkFrame(card, fg_color="transparent")
        header.pack(fill="x", padx=12, pady=(10, 4))

        status_label = ctk.CTkLabel(
            header, text=task.status, text_color=MAC_TEXT_SUB, font=FONT_SMALL
        )
        status_label.pack(side="right", padx=2)

        title_label = ctk.CTkLabel(
            header,
            text=task.title[:38],
            text_color=MAC_TEXT_MAIN,
            font=FONT_BOLD,
            anchor="w",
        )
        title_label.pack(side="left", fill="x", expand=True, padx=(0, 10))

        progress_frame = ctk.CTkFrame(card, fg_color="transparent")
        progress_frame.pack(fill="x", padx=12, pady=4)

        progress_bar = ctk.CTkProgressBar(
            progress_frame,
            fg_color=MAC_CONTROL,
            progress_color=MAC_BLUE,
            height=4,
            corner_radius=2,
        )
        progress_bar.set(0)
        progress_bar.pack(side="left", fill="x", expand=True, pady=4)

        percent_label = ctk.CTkLabel(
            progress_frame,
            text="0%",
            text_color=MAC_TEXT_SUB,
            font=FONT_SMALL,
            width=45,
            anchor="e",
        )
        percent_label.pack(side="right", padx=(6, 0))

        log_text = ctk.CTkTextbox(
            card,
            height=60,
            fg_color=MAC_BG,
            text_color=MAC_TEXT_SUB,
            corner_radius=8,
            font=FONT_MONO,
            border_width=0,
        )
        log_text.configure(state="disabled")

        playlist_frame = ctk.CTkScrollableFrame(
            card,
            height=120,
            fg_color=MAC_BG,
            corner_radius=8,
            scrollbar_button_color=MAC_SCROLLBAR,
        )

        controls = ctk.CTkFrame(card, fg_color="transparent")
        controls.pack(fill="x", padx=8, pady=(2, 10))

        format_text = {"video_audio": "Видео", "audio_mp3": "MP3", "audio_wav": "WAV"}
        mute_badge = " • 🔇" if task.mute_audio and task.format_type == "video_audio" else ""
        quality_badge = f" • {task.quality}" if task.format_type == "video_audio" else ""
        info_label = ctk.CTkLabel(
            controls,
            text=f"{format_text.get(task.format_type)}{quality_badge}{mute_badge}",
            text_color=MAC_TEXT_SUB,
            font=FONT_SMALL,
        )
        info_label.pack(side="left", padx=4)

        btn_cfg = {"width": 28, "height": 28, "corner_radius": 6, "font": FONT_MAIN}

        ctk.CTkButton(
            controls,
            text="✕",
            fg_color="transparent",
            text_color=MAC_TEXT_SUB,
            hover_color=MAC_HOVER,
            command=lambda tid=task.id: self.delete_task(tid),
            **btn_cfg,
        ).pack(side="right", padx=1)

        ctk.CTkButton(
            controls,
            text="📂",
            fg_color="transparent",
            text_color=MAC_BLUE,
            hover_color=MAC_HOVER,
            command=lambda d=task.download_dir: self.open_folder(d),
            **btn_cfg,
        ).pack(side="right", padx=1)

        ctk.CTkButton(
            controls,
            text="ℹ",
            fg_color="transparent",
            text_color=MAC_TEXT_SUB,
            hover_color=MAC_HOVER,
            command=lambda tid=task.id: self.toggle_log(tid),
            **btn_cfg,
        ).pack(side="right", padx=1)

        if task.is_playlist:
            ctk.CTkButton(
                controls,
                text="▤",
                fg_color="transparent",
                text_color=MAC_TEXT_SUB,
                hover_color=MAC_HOVER,
                command=lambda tid=task.id: self.toggle_playlist(tid),
                **btn_cfg,
            ).pack(side="right", padx=1)

        start_btn = ctk.CTkButton(
            controls,
            text="▶",
            fg_color="transparent",
            text_color=MAC_GREEN,
            hover_color=MAC_HOVER,
            command=lambda tid=task.id: self.start_task(tid),
            **btn_cfg,
        )
        start_btn.pack(side="right", padx=1)

        task.ui_elements = {
            "frame": card,
            "controls": controls,
            "title_label": title_label,
            "status_label": status_label,
            "progress_bar": progress_bar,
            "percent_label": percent_label,
            "log_text": log_text,
            "log_visible": False,
            "start_btn": start_btn,
            "playlist_frame": playlist_frame,
            "playlist_visible": False,
        }

        self._bind_main_scroll(card, exclude_widgets=(playlist_frame, log_text))

    def toggle_log(self, task_id: int) -> None:
        task = self.tasks.get(task_id)
        if not task:
            return
        if task.ui_elements.get("playlist_visible"):
            self.toggle_playlist(task_id)

        log_text = task.ui_elements["log_text"]
        if task.ui_elements["log_visible"]:
            log_text.pack_forget()
            task.ui_elements["log_visible"] = False
        else:
            log_text.pack(fill="x", padx=12, pady=4, before=task.ui_elements["controls"])
            task.ui_elements["log_visible"] = True
            self.update_log_display(task)

    def toggle_playlist(self, task_id: int) -> None:
        task = self.tasks.get(task_id)
        if not task:
            return
        if task.ui_elements.get("log_visible"):
            self.toggle_log(task_id)

        pl_frame = task.ui_elements["playlist_frame"]
        if task.ui_elements["playlist_visible"]:
            pl_frame.pack_forget()
            task.ui_elements["playlist_visible"] = False
        else:
            pl_frame.pack(fill="x", padx=12, pady=4, before=task.ui_elements["controls"])
            task.ui_elements["playlist_visible"] = True

    def start_task(self, task_id: int) -> None:
        task = self.tasks.get(task_id)
        if not task or task.status in ("Скачивание...", "Конвертация..."):
            return

        ui = task.ui_elements
        if not ui.get("frame") or not ui["frame"].winfo_exists():
            return

        if not self._components_ready:
            messagebox.showinfo(
                APP_NAME, "Подождите, ещё идёт установка компонентов."
            )
            return

        # На macOS проверяем доступ к cookies из главного процесса (вызывает системный запрос
        # или сразу показывает 1-клик подсказку для YouTube, если macOS заблокировала папку браузера).
        cookies_mode = self.cookies_mode
        cookies_file = self.cookies_file_path
        url_lower = task.url.lower()
        is_youtube = "youtube.com" in url_lower or "youtu.be" in url_lower
        if IS_MAC and cookies_mode in SUPPORTED_BROWSERS:
            access = check_browser_cookies_access(cookies_mode)
            if access == "permission_denied":
                if is_youtube:
                    task.add_log(
                        f"macOS заблокировала доступ к cookies {cookies_mode} (нужен «Доступ к диску»)."
                    )
                    MacPermissionDialog(
                        self,
                        cookies_mode,
                        on_retry=lambda tid=task_id: self.start_task(tid),
                    )
                    return
                cookies_mode = "Выкл"

        task.status = "Скачивание..."
        task.progress = 0.0
        task.downloaded_files.clear()
        ui["status_label"].configure(text=task.status, text_color=MAC_TEXT_SUB)
        ui["progress_bar"].configure(progress_color=MAC_BLUE)
        ui["progress_bar"].set(0)
        ui["percent_label"].configure(text="0%", text_color=MAC_TEXT_SUB)
        ui["start_btn"].configure(state="disabled")
        task.add_log("Запуск...")
        self.update_log_display(task)

        def _on_title(title: str) -> None:
            task.title = title
            self._safe_config(ui["title_label"], text=title[:38])

        def _on_status(text: str, color: str | None) -> None:
            kwargs = {"text": text}
            if color:
                kwargs["text_color"] = color
            self._safe_config(ui["status_label"], **kwargs)

        last_pct_text = ""

        def _on_progress(frac: float, pct_text: str) -> None:
            nonlocal last_pct_text
            if pct_text == last_pct_text:
                return
            last_pct_text = pct_text
            self._safe_set(ui["progress_bar"], frac)
            self._safe_config(ui["percent_label"], text=pct_text)

        def _on_done(success: bool) -> None:
            if task.is_cancelled:
                return
            if success:
                task.status = "Завершено"
                self._safe_config(ui["status_label"], text="Завершено", text_color=MAC_GREEN)
                self._safe_config(ui["progress_bar"], progress_color=MAC_GREEN)
                self._safe_set(ui["progress_bar"], 1.0)
                self._safe_config(ui["percent_label"], text="100%", text_color=MAC_GREEN)
                task.add_log("Успех!")
            else:
                task.status = "Ошибка"
                self._safe_config(ui["status_label"], text="Ошибка", text_color=MAC_RED)
                self._safe_config(ui["progress_bar"], progress_color=MAC_RED)
                self._safe_config(ui["percent_label"], text_color=MAC_RED)
                self._safe_config(ui["start_btn"], state="normal")
            self.update_log_display(task)

        if task.is_playlist:
            threading.Thread(
                target=self.engine.fetch_playlist_items,
                args=(
                    task,
                    cookies_mode,
                    cookies_file,
                    lambda items: self._build_playlist_ui(task, items),
                    _on_title,
                ),
                daemon=True,
            ).start()

        threading.Thread(
            target=self.engine.run_download,
            args=(
                task,
                cookies_mode,
                cookies_file,
                _on_title,
                _on_status,
                _on_progress,
                lambda: self.update_log_display(task),
                _on_done,
            ),
            daemon=True,
        ).start()

    def _build_playlist_ui(self, task: VideoDownloadTask, items: list[str]) -> None:
        task.playlist_items = items

        def _render() -> None:
            pl_frame = task.ui_elements.get("playlist_frame")
            if not pl_frame or not pl_frame.winfo_exists():
                return
            for w in pl_frame.winfo_children():
                w.destroy()
            for i, title in enumerate(items, start=1):
                ctk.CTkLabel(
                    pl_frame,
                    text=f"{i}. {title}",
                    text_color=MAC_TEXT_SUB,
                    font=FONT_SMALL,
                    anchor="w",
                ).pack(fill="x", pady=1)

        self.after(0, _render)

    def update_log_display(self, task: VideoDownloadTask) -> None:
        if not task.ui_elements.get("log_visible"):
            return

        def _update() -> None:
            if not task.ui_elements.get("log_visible"):
                return
            log_box = task.ui_elements.get("log_text")
            if not log_box or not log_box.winfo_exists():
                return
            log_box.configure(state="normal")
            log_box.delete("1.0", "end")
            log_box.insert("end", "\n".join(task.log[-12:]))
            log_box.configure(state="disabled")
            log_box.see("end")

        self.after(0, _update)

    def delete_task(self, task_id: int) -> None:
        task = self.tasks.pop(task_id, None)
        if not task:
            return

        task.is_cancelled = True
        if task.process:
            terminate_process(task.process)

        frame = task.ui_elements.get("frame")
        if frame and frame.winfo_exists():
            frame.destroy()

        if not self.tasks and not self.empty_label.winfo_ismapped():
            self.empty_label.pack(pady=40)

    def open_folder(self, target_dir: str | None = None) -> None:
        path = target_dir or self.download_dir
        try:
            os.makedirs(path, exist_ok=True)
            if IS_MAC:
                subprocess.Popen(["open", path])
            elif IS_WIN:
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception as e:
            messagebox.showerror("Ошибка", f"Не удалось открыть папку: {e}")

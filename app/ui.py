import os
import platform
import subprocess
import threading
import time
import tkinter as tk
import urllib.parse
import webbrowser
from tkinter import filedialog, messagebox

import customtkinter as ctk

from app.binaries import BinaryManager
from app.config import (
    ALL_KNOWN_BROWSERS,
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
    MAC_FIELD,
    MAC_FIELD_BTN,
    MAC_GREEN,
    MAC_HOVER,
    MAC_PANEL,
    MAC_RED,
    MAC_SCROLLBAR,
    MAC_SEG_TRACK,
    MAC_SEP,
    MAC_TEXT_MAIN,
    MAC_TEXT_SUB,
    get_resource_path,
)
from app.downloader import (
    DownloadEngine,
    ErrorDiagnosis,
    VideoDownloadTask,
    check_search_preview_url,
    extract_clean_url,
    terminate_process,
)
from app.keyboard import attach_entry_context_menu, bind_cross_platform_shortcuts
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


def _apply_window_icon(win: tk.Misc) -> None:
    """Устанавливает объёмную иконку цветочка ✿ (включая Windows, где CTk перебивает иконку через 200ms)."""
    try:
        is_dark = ctk.get_appearance_mode().lower() == "dark"
        if IS_WIN:
            ico_name = "assets/icon.ico" if is_dark else "assets/icon_light.ico"
            ico_path = get_resource_path(ico_name)
            if ico_path.is_file():
                win.iconbitmap(str(ico_path))  # type: ignore[attr-defined]
                return
        png_name = "assets/icon_dark.png" if is_dark else "assets/icon_light.png"
        png_path = get_resource_path(png_name)
        if not png_path.is_file():
            png_path = get_resource_path("assets/icon.png")
        if png_path.is_file():
            img = tk.PhotoImage(file=str(png_path))
            setattr(win, "_app_icon", img)
            win.iconphoto(True, img)  # type: ignore[attr-defined]
    except Exception:
        pass


def _position_and_show_dialog(dialog: ctk.CTkToplevel, parent: tk.Misc, width: int, height: int) -> None:
    """Показывает диалог плавно ровно по центру родительского окна."""
    dialog.update_idletasks()
    # На Windows с масштабированием DPI (125%/150%) автоматически добавляем высоту, чтобы ничего не обрезалось
    final_h = max(height, dialog.winfo_reqheight() + 12)
    px = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
    py = max(40, parent.winfo_rooty() + (parent.winfo_height() - final_h) // 2)
    dialog.geometry(f"{width}x{final_h}+{px}+{py}")
    dialog.update_idletasks()
    if IS_MAC:
        dialog.deiconify()
    dialog.lift()
    dialog.focus_force()
    if IS_WIN:
        dialog.after(250, lambda: _apply_window_icon(dialog))


class MacPermissionDialog(ctk.CTkToplevel):
    """Минималистичное окно помощи, если macOS заблокировала доступ к cookies браузера."""

    def __init__(
        self,
        parent: "VideoDownloaderApp",
        browser_name: str,
        on_retry,
    ) -> None:
        super().__init__(parent)
        if IS_MAC:
            self.withdraw()
        self.parent = parent
        self.on_retry = on_retry

        self.title("Доступ к cookies")
        self.resizable(False, False)
        self.configure(fg_color=MAC_BG)
        if not IS_MAC:
            self.transient(parent)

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
                "Для YouTube нужны cookies браузера, но macOS скрыла их от приложения.\n"
                "Добавьте Video Downloader в «Доступ к диску» один раз и перезапустите "
                "(или выберите другой браузер в Настройках)."
            ),
            font=FONT_SMALL,
            text_color=MAC_TEXT_SUB,
            anchor="w",
            justify="left",
            wraplength=308,
        ).pack(fill="x", padx=14, pady=(0, 12))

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
        ).pack(fill="x", padx=14, pady=(0, 8))

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=14, pady=(0, 12))

        ctk.CTkButton(
            btn_row,
            text="Настройки браузера",
            height=28,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_FIELD,
            hover_color=MAC_HOVER,
            text_color=MAC_TEXT_MAIN,
            command=self._open_settings,
        ).pack(side="left", fill="x", expand=True)

        ctk.CTkButton(
            btn_row,
            text="Повторить",
            height=28,
            width=92,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_FIELD,
            hover_color=MAC_HOVER,
            text_color=MAC_TEXT_MAIN,
            command=self._retry,
        ).pack(side="right", padx=(8, 0))

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda e: self._on_close())
        _position_and_show_dialog(self, parent, 360, 250)

    def _on_close(self) -> None:
        self.parent._permission_dialog = None
        self.destroy()

    def _open_macos_privacy(self) -> None:
        try:
            subprocess.Popen([
                "open",
                "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles",
            ])
        except Exception:
            pass

    def _open_settings(self) -> None:
        self._on_close()
        self.parent.open_settings()

    def _retry(self) -> None:
        self._on_close()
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
        if IS_MAC:
            self.withdraw()
        self.parent = parent
        self.info = info
        self.on_restart_required = on_restart_required
        self._downloading = False

        self.title("Обновление")
        self.resizable(False, False)
        self.configure(fg_color=MAC_BG)
        if not IS_MAC:
            self.transient(parent)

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
            fg_color=MAC_SEG_TRACK,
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
            fg_color=MAC_FIELD,
            hover_color=MAC_HOVER,
            text_color=MAC_TEXT_MAIN,
            command=self._on_close,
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

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda e: self._on_close())
        _position_and_show_dialog(self, parent, 340, 178)

    def _on_close(self) -> None:
        self.parent._update_dialog = None
        self.destroy()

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
                    self.after(0, self._on_close)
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
    """Окно «Настройки и О приложении»: тема, автозагрузка, cookies, обновления, о программе."""

    def __init__(self, parent: "VideoDownloaderApp") -> None:
        super().__init__(parent)
        if IS_MAC:
            self.withdraw()
        self.parent = parent
        self._checking = False

        self.title("Настройки")
        self.resizable(False, False)
        self.configure(fg_color=MAC_BG)
        # Не вызываем transient на macOS: из-за бага Tk/Aqua transient-окна
        # перескакивают между рабочими столами (Spaces) и исчезают.
        if not IS_MAC:
            self.transient(parent)

        # 1. Тема оформления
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
            fg_color=MAC_SEG_TRACK,
            selected_color=MAC_BLUE,
            selected_hover_color=MAC_BLUE_HOVER,
            unselected_color=MAC_SEG_TRACK,
            unselected_hover_color=MAC_HOVER,
            text_color=MAC_TEXT_MAIN,
            command=self._on_theme_change,
        )
        self.theme_seg.set(current_label)
        self.theme_seg.pack(fill="x", padx=12, pady=(0, 12))
        sync_segmented_colors(self.theme_seg)

        # 2. Загрузки и Cookies (YouTube)
        dl_card = ctk.CTkFrame(
            self, fg_color=MAC_PANEL, corner_radius=12, border_width=1, border_color=MAC_BORDER
        )
        dl_card.pack(fill="x", padx=14, pady=(0, 8))

        auto_row = ctk.CTkFrame(dl_card, fg_color="transparent")
        auto_row.pack(fill="x", padx=12, pady=(10, 8))

        ctk.CTkLabel(
            auto_row,
            text="Автозагрузка при добавлении",
            font=FONT_SMALL,
            text_color=MAC_TEXT_MAIN,
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        self.auto_check = ctk.CTkCheckBox(
            auto_row,
            text="",
            width=22,
            height=22,
            checkbox_width=20,
            checkbox_height=20,
            corner_radius=6,
            border_width=2,
            border_color=("#AEAEB2", "#636366"),
            fg_color=MAC_BLUE,
            hover_color=MAC_BLUE_HOVER,
            checkmark_color="#FFFFFF",
            variable=parent.auto_download_var,
            command=parent.on_auto_download_changed,
        )
        self.auto_check.pack(side="right")

        ctk.CTkFrame(dl_card, height=1, fg_color=MAC_SEP).pack(fill="x", padx=12, pady=(0, 8))

        cookies_row = ctk.CTkFrame(dl_card, fg_color="transparent")
        cookies_row.pack(fill="x", padx=12, pady=(0, 4))

        ctk.CTkLabel(
            cookies_row,
            text="Браузер (YouTube):",
            font=FONT_SMALL,
            text_color=MAC_TEXT_MAIN,
            anchor="w",
        ).pack(side="left")

        browser_choices = list(SUPPORTED_BROWSERS) + ["Файл...", "Выкл"]
        self.cookies_menu = ctk.CTkOptionMenu(
            cookies_row,
            values=browser_choices,
            height=28,
            width=138,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_FIELD,
            button_color=MAC_FIELD_BTN,
            button_hover_color=MAC_BLUE,
            dropdown_fg_color=MAC_PANEL,
            dropdown_hover_color=MAC_BLUE,
            text_color=MAC_TEXT_MAIN,
            command=self._on_cookies_change,
        )
        self.cookies_menu.set(parent.cookies_mode if parent.cookies_mode in browser_choices else "Выкл")
        self.cookies_menu.pack(side="right")

        self.cookies_hint = ctk.CTkLabel(
            dl_card,
            text=self._cookies_hint_text(),
            font=FONT_SMALL,
            text_color=MAC_TEXT_SUB,
            anchor="w",
            justify="left",
            wraplength=310,
        )
        self.cookies_hint.pack(fill="x", padx=12, pady=(2, 10))

        # 3. Обновления всех компонентов и приложения
        upd_card = ctk.CTkFrame(
            self, fg_color=MAC_PANEL, corner_radius=12, border_width=1, border_color=MAC_BORDER
        )
        upd_card.pack(fill="x", padx=14, pady=(0, 8))

        self.check_btn = ctk.CTkButton(
            upd_card,
            text="Проверить обновления",
            height=30,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color=MAC_BLUE,
            hover_color=MAC_BLUE_HOVER,
            text_color="#FFFFFF",
            command=self._check_all_updates,
        )
        self.check_btn.pack(fill="x", padx=12, pady=(10, 6))

        self.status_lbl = ctk.CTkLabel(
            upd_card,
            text="Проверяет приложение, yt-dlp, FFmpeg и JS-рантайм",
            font=FONT_SMALL,
            text_color=MAC_TEXT_SUB,
            anchor="w",
            justify="left",
            wraplength=310,
        )
        self.status_lbl.pack(fill="x", padx=12, pady=(0, 10))

        # 4. О приложении (автор, версия 3.0 и кнопка баг-репорта)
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
        ).pack(pady=(2, 4))

        ctk.CTkButton(
            about_frame,
            text="Сообщить об ошибке (GitHub)",
            height=24,
            corner_radius=8,
            font=FONT_SMALL,
            fg_color="transparent",
            hover_color=MAC_HOVER,
            text_color=MAC_BLUE,
            command=self._open_bug_report,
        ).pack()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda e: self._on_close())
        _position_and_show_dialog(self, parent, 364, 495)

    def _cookies_hint_text(self) -> str:
        if self.parent.cookies_mode == "Файл..." and self.parent.cookies_file_path:
            return (
                f"Файл: {os.path.basename(self.parent.cookies_file_path)[:30]} "
                "(из расширения Get cookies.txt LOCALLY)."
            )
        return "Выберите браузер, в котором вы вошли в YouTube (определяется автоматически)."

    def _on_cookies_change(self, choice: str) -> None:
        self.parent.on_cookies_mode_change(choice)
        self.cookies_menu.set(self.parent.cookies_mode)
        self.cookies_hint.configure(text=self._cookies_hint_text())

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
        ctk.set_appearance_mode(
            saved_theme if saved_theme in ("system", "dark", "light") else "system"
        )

        super().__init__()
        if IS_MAC:
            # На Windows withdraw() внутри CTk.__init__ до mainloop() оставляет окно невидимым в фоне!
            self.withdraw()

        self.title(APP_NAME)
        self.geometry("420x600")
        self.minsize(400, 500)
        if IS_WIN:
            # На Windows перерисовка ширины в CustomTkinter сильно дёргает канвасы;
            # оставляем плавное изменение высоты окна для списка загрузок.
            self.resizable(False, True)
        self.configure(fg_color=MAC_BG)
        self._apply_app_icon()

        self.binaries = BinaryManager()
        self.engine = DownloadEngine(self.binaries)

        self.tasks: dict[int, VideoDownloadTask] = {}
        self._next_task_id = 0
        self._components_ready = False
        self._settings_dialog: SettingsDialog | None = None
        self._update_dialog: UpdateDialog | None = None
        self._permission_dialog: MacPermissionDialog | None = None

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

        self.update_idletasks()
        if IS_MAC:
            self.deiconify()
        if IS_WIN:
            # Перебиваем дефолтную иконку CustomTkinter, которую CTk ставит через after(200)
            self.after(250, self._apply_app_icon)
        self.after(150, self._startup_checks)

    def _apply_app_icon(self) -> None:
        """Устанавливает объёмную иконку цветочка ✿ под текущую тему (Светлая / Тёмная)."""
        _apply_window_icon(self)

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
            self._settings_dialog.deiconify()
            self._settings_dialog.lift()
            self._settings_dialog.focus_force()
            return
        self._settings_dialog = SettingsDialog(self)

    def _open_permission_dialog(self, browser_name: str, task_id: int) -> None:
        if self._permission_dialog and self._permission_dialog.winfo_exists():
            self._permission_dialog.deiconify()
            self._permission_dialog.lift()
            self._permission_dialog.focus_force()
            return
        self._permission_dialog = MacPermissionDialog(
            self,
            browser_name,
            on_retry=lambda tid=task_id: self.start_task(tid),
        )

    def apply_theme(self, mode: str) -> None:
        if mode not in ("system", "dark", "light"):
            mode = "system"
        self.config_store.set("theme", mode)
        ctk.set_appearance_mode(mode)

        def _post_theme() -> None:
            self._refresh_segmented_buttons()
            self._apply_app_icon()

        self.after(20, _post_theme)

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

    def _start_queued_tasks_if_auto(self) -> None:
        if not (self._components_ready and self.auto_download_var.get()):
            return
        for tid, task in list(self.tasks.items()):
            if task.status == "В очереди" and not task.is_cancelled:
                self.start_task(tid)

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
            self.after(550, self._start_queued_tasks_if_auto)
            self.after(650, self._start_background_updates)

    def _start_background_updates(self) -> None:
        def _worker() -> None:
            self.binaries.update_yt_dlp_silently(self.config_store)
            update_info = check_app_update()
            if update_info:
                self.after(0, lambda info=update_info: self._show_update_dialog(info))

        threading.Thread(target=_worker, daemon=True).start()

    def _show_update_dialog(self, info: AppUpdateInfo) -> None:
        if not self.winfo_exists():
            return
        if self._update_dialog and self._update_dialog.winfo_exists():
            self._update_dialog.focus_force()
            self._update_dialog.lift()
            return
        self._update_dialog = UpdateDialog(self, info, on_restart_required=self._on_close)

    # --- Файловая система и горячие клавиши ---

    def create_download_dir(self, directory: str | None = None) -> None:
        target = directory or self.download_dir
        try:
            os.makedirs(target, exist_ok=True)
        except Exception as e:
            messagebox.showerror("Ошибка", f"Не удалось создать папку: {e}")

    def bind_hotkeys(self) -> None:
        bind_cross_platform_shortcuts(
            self,
            on_action=self.handle_shortcut_action,
            entry_widgets=[self.url_entry],
        )
        attach_entry_context_menu(
            self.url_entry,
            on_paste=self.paste_url,
            on_select_all=self.select_all_url,
        )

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

    def handle_shortcut_action(self, action: str, event: tk.Event) -> str | None:
        if action == "settings":
            self.open_settings()
            return "break"

        focused = self.focus_get()
        if focused is not None and focused.winfo_toplevel() is not self:
            return None

        # Если фокус в текстовом логе — разрешаем копировать и выделять всё в нём
        if isinstance(focused, tk.Text):
            if action == "copy":
                focused.event_generate("<<Copy>>")
                return "break"
            if action == "select_all":
                focused.tag_add("sel", "1.0", "end-1c")
                return "break"
            return None

        inner_entry = getattr(self.url_entry, "_entry", None)
        if action == "paste":
            return self.paste_url()
        if action == "select_all":
            return self.select_all_url(event)
        if action == "copy" and inner_entry is not None:
            inner_entry.event_generate("<<Copy>>")
            return "break"
        if action == "cut" and inner_entry is not None:
            inner_entry.event_generate("<<Cut>>")
            return "break"
        return None

    def paste_url(self):
        try:
            clip = self.clipboard_get().strip()
            if not clip:
                return "break"
            self.url_entry.focus_set()
            if hasattr(self.url_entry, "_deactivate_placeholder"):
                try:
                    self.url_entry._deactivate_placeholder()
                except Exception:
                    pass
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, clip)
        except Exception:
            pass
        return "break"

    # --- Настройки UI ---

    def on_auto_download_changed(self) -> None:
        self.config_store.set("auto_download", bool(self.auto_download_var.get()))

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
            return

        self.cookies_mode = choice
        self.config_store.set("cookies_mode", self.cookies_mode)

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

    def choose_folder(self) -> None:
        folder = filedialog.askdirectory(
            title="Выберите папку для загрузок", initialdir=self.download_dir
        )
        if folder:
            self.download_dir = folder
            self.config_store.set("download_dir", folder)
            self.create_download_dir(self.download_dir)

    # --- Построение главного окна (минималистичный чистый экран) ---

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

        # Двухколоночная структура настроек (Видео / Аудио)
        settings_frame = ctk.CTkFrame(self, fg_color="transparent")
        settings_frame.pack(side="top", fill="x", padx=16, pady=(0, 8))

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
            fg_color=MAC_SEG_TRACK,
            progress_color=MAC_BLUE,
            height=4,
            corner_radius=2,
        )
        self.setup_progress.pack(fill="x", padx=12, pady=(0, 10))
        self.setup_progress.set(0)

        self.separator = ctk.CTkFrame(self, height=1, fg_color=MAC_SEP)
        self.separator.pack(fill="x", padx=16, pady=(4, 0))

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

    def _on_main_mousewheel(self, event) -> None:
        try:
            canvas = self.tasks_container._parent_canvas
            yview = canvas.yview()
            if IS_MAC:
                delta = event.delta
                step = -max(1, int(round(delta))) if delta > 0 else (max(1, int(round(abs(delta)))) if delta < 0 else 0)
            else:
                # На Windows стандартный щелчок колеса = 120 -> 3 единицы для плавного отклика
                step = -3 if event.delta > 0 else (3 if event.delta < 0 else 0)
            if step == 0:
                return
            if (step < 0 and yview[0] <= 0.001) or (step > 0 and yview[1] >= 0.999):
                return
            canvas.yview_scroll(step, "units")
        except Exception:
            pass

    def _bind_main_scroll(self, widget, exclude_widgets=None) -> None:
        if exclude_widgets and widget in exclude_widgets:
            return
        if isinstance(widget, (ctk.CTkScrollableFrame, ctk.CTkTextbox, tk.Text)):
            return

        widget.bind("<MouseWheel>", self._on_main_mousewheel, add="+")
        if not IS_MAC and not IS_WIN:
            widget.bind(
                "<Button-4>",
                lambda e: self.tasks_container._parent_canvas.yview_scroll(-2, "units"),
                add="+",
            )
            widget.bind(
                "<Button-5>",
                lambda e: self.tasks_container._parent_canvas.yview_scroll(2, "units"),
                add="+",
            )

        for child in widget.winfo_children():
            self._bind_main_scroll(child, exclude_widgets)

    # --- Управление задачами ---

    def add_task(self) -> None:
        url = extract_clean_url(self.url_entry.get())
        if not url:
            self.focus()
            return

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
            fg_color=MAC_SEG_TRACK,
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

        # Тяжёлые блоки (ошибка, лог, список плейлиста) создаём лениво — только при открытии,
        # чтобы не нагружать отрисовку и ресайз окна на Windows.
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
            "error_box": None,
            "error_title": None,
            "error_hint": None,
            "error_action_btn": None,
            "log_text": None,
            "log_visible": False,
            "log_update_pending": False,
            "start_btn": start_btn,
            "playlist_frame": None,
            "playlist_visible": False,
        }

        self._bind_main_scroll(card)

    def _ensure_error_box(self, task: VideoDownloadTask) -> ctk.CTkFrame | None:
        ui = task.ui_elements
        if ui.get("error_box") is not None:
            return ui["error_box"]
        card = ui.get("frame")
        if not card or not card.winfo_exists():
            return None
        error_box = ctk.CTkFrame(card, fg_color=MAC_BG, corner_radius=8)
        error_title = ctk.CTkLabel(
            error_box, text="", text_color=MAC_RED, font=FONT_SMALL, anchor="w"
        )
        error_title.pack(fill="x", padx=10, pady=(6, 1))
        error_hint = ctk.CTkLabel(
            error_box,
            text="",
            text_color=MAC_TEXT_SUB,
            font=FONT_SMALL,
            anchor="w",
            justify="left",
            wraplength=320,
        )
        error_hint.pack(fill="x", padx=10, pady=(0, 6))
        error_action_btn = ctk.CTkButton(
            error_box,
            text="Открыть Настройки",
            height=24,
            corner_radius=6,
            font=FONT_SMALL,
            fg_color=MAC_BLUE,
            hover_color=MAC_BLUE_HOVER,
            text_color="#FFFFFF",
            command=self.open_settings,
        )
        ui["error_box"] = error_box
        ui["error_title"] = error_title
        ui["error_hint"] = error_hint
        ui["error_action_btn"] = error_action_btn
        self._bind_main_scroll(error_box)
        return error_box

    def _ensure_log_box(self, task: VideoDownloadTask) -> ctk.CTkTextbox | None:
        ui = task.ui_elements
        if ui.get("log_text") is not None:
            return ui["log_text"]
        card = ui.get("frame")
        if not card or not card.winfo_exists():
            return None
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
        ui["log_text"] = log_text
        return log_text

    def _ensure_playlist_frame(self, task: VideoDownloadTask) -> ctk.CTkScrollableFrame | None:
        ui = task.ui_elements
        if ui.get("playlist_frame") is not None:
            return ui["playlist_frame"]
        card = ui.get("frame")
        if not card or not card.winfo_exists():
            return None
        playlist_frame = ctk.CTkScrollableFrame(
            card,
            height=120,
            fg_color=MAC_BG,
            corner_radius=8,
            scrollbar_button_color=MAC_SCROLLBAR,
        )
        ui["playlist_frame"] = playlist_frame
        return playlist_frame

    def _show_card_error(self, task: VideoDownloadTask, diagnosis: ErrorDiagnosis) -> None:
        def _render() -> None:
            ui = task.ui_elements
            box = self._ensure_error_box(task)
            if not box or not box.winfo_exists():
                return
            ui["error_title"].configure(text=diagnosis.title)
            ui["error_hint"].configure(text=diagnosis.hint)
            btn = ui["error_action_btn"]
            if diagnosis.action == "open_settings":
                btn.configure(text="Выбрать браузер в Настройках", command=self.open_settings)
                if not btn.winfo_ismapped():
                    btn.pack(fill="x", padx=10, pady=(0, 8))
            elif diagnosis.action == "macos_permission":
                btn.configure(
                    text="Настроить доступ в macOS",
                    command=lambda tid=task.id, b=self.cookies_mode: self._open_permission_dialog(b, tid),
                )
                if not btn.winfo_ismapped():
                    btn.pack(fill="x", padx=10, pady=(0, 8))
            else:
                if btn.winfo_ismapped():
                    btn.pack_forget()
            if not box.winfo_ismapped():
                box.pack(fill="x", padx=12, pady=(2, 4), before=ui["controls"])

        self.after(0, _render)

    def _hide_card_error(self, task: VideoDownloadTask) -> None:
        box = task.ui_elements.get("error_box")
        if box and box.winfo_exists() and box.winfo_ismapped():
            box.pack_forget()

    def toggle_log(self, task_id: int) -> None:
        task = self.tasks.get(task_id)
        if not task:
            return
        if task.ui_elements.get("playlist_visible"):
            self.toggle_playlist(task_id)

        log_text = self._ensure_log_box(task)
        if not log_text:
            return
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

        pl_frame = self._ensure_playlist_frame(task)
        if not pl_frame:
            return
        if task.ui_elements["playlist_visible"]:
            pl_frame.pack_forget()
            task.ui_elements["playlist_visible"] = False
        else:
            pl_frame.pack(fill="x", padx=12, pady=4, before=task.ui_elements["controls"])
            task.ui_elements["playlist_visible"] = True
            if task.playlist_items and not pl_frame.winfo_children():
                self._render_playlist_items(pl_frame, task.playlist_items)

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

        self._hide_card_error(task)

        # Проверяем, не вставлена ли ссылка на превью из поиска Яндекса / Google
        search_diag = check_search_preview_url(task.url)
        if search_diag:
            task.status = "Ошибка"
            task.last_error = search_diag
            task.add_log(f"{search_diag.title}. {search_diag.hint}")
            ui["status_label"].configure(text="Ошибка", text_color=MAC_RED)
            ui["progress_bar"].configure(progress_color=MAC_RED)
            ui["percent_label"].configure(text_color=MAC_RED)
            ui["start_btn"].configure(state="normal")
            self._show_card_error(task, search_diag)
            self.update_log_display(task)
            return

        cookies_mode = self.cookies_mode
        cookies_file = self.cookies_file_path
        url_lower = task.url.lower()
        is_youtube = "youtube.com" in url_lower or "youtu.be" in url_lower
        if IS_MAC and cookies_mode in ALL_KNOWN_BROWSERS:
            access = check_browser_cookies_access(cookies_mode)
            if access == "permission_denied":
                if is_youtube:
                    diag = ErrorDiagnosis(
                        title=f"macOS блокирует cookies {cookies_mode}",
                        hint="Откройте «Доступ к диску» для Video Downloader или выберите другой браузер в Настройках.",
                        action="macos_permission",
                    )
                    task.last_error = diag
                    task.add_log(diag.title)
                    self._show_card_error(task, diag)
                    self._open_permission_dialog(cookies_mode, task_id)
                    return
                cookies_mode = "Выкл"

        task.status = "Скачивание..."
        task.progress = 0.0
        task.last_error = None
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
        last_progress_ts = 0.0

        def _on_progress(frac: float, pct_text: str) -> None:
            nonlocal last_pct_text, last_progress_ts
            now = time.monotonic()
            if pct_text == last_pct_text:
                return
            if frac < 1.0 and (now - last_progress_ts) < 0.08:
                return
            last_pct_text = pct_text
            last_progress_ts = now

            def _apply(f: float = frac, t: str = pct_text) -> None:
                bar = ui.get("progress_bar")
                lbl = ui.get("percent_label")
                if bar and bar.winfo_exists():
                    bar.set(f)
                if lbl and lbl.winfo_exists():
                    lbl.configure(text=t)

            self.after(0, _apply)

        def _on_done(success: bool, diagnosis: ErrorDiagnosis | None) -> None:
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
                if diagnosis:
                    self._show_card_error(task, diagnosis)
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

    def _render_playlist_items(self, pl_frame: ctk.CTkScrollableFrame, items: list[str]) -> None:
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

    def _build_playlist_ui(self, task: VideoDownloadTask, items: list[str]) -> None:
        task.playlist_items = items

        def _render() -> None:
            pl_frame = task.ui_elements.get("playlist_frame")
            if not pl_frame or not pl_frame.winfo_exists():
                return
            self._render_playlist_items(pl_frame, items)

        self.after(0, _render)

    def update_log_display(self, task: VideoDownloadTask) -> None:
        if not task.ui_elements.get("log_visible"):
            return
        if task.ui_elements.get("log_update_pending"):
            return
        task.ui_elements["log_update_pending"] = True

        def _update() -> None:
            task.ui_elements["log_update_pending"] = False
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

        self.after(60, _update)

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

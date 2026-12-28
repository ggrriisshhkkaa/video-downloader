"""Кроссплатформенная обработка горячих клавиш, независимая от раскладки клавиатуры."""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from app.constants import IS_MAC, IS_WIN

# Физические коды клавиш (не зависят от русской / английской / любой другой раскладки)
_WIN_VK_ACTIONS: dict[int, str] = {
    65: "select_all",  # VK_A (Ф)
    67: "copy",        # VK_C (С)
    86: "paste",       # VK_V (М)
    88: "cut",         # VK_X (Ч)
    90: "undo",        # VK_Z (Я)
    188: "settings",   # VK_OEM_COMMA (Б)
}

_MAC_VK_ACTIONS: dict[int, str] = {
    0: "select_all",   # kVK_ANSI_A (Ф)
    8: "copy",         # kVK_ANSI_C (С)
    9: "paste",        # kVK_ANSI_V (М)
    7: "cut",          # kVK_ANSI_X (Ч)
    6: "undo",         # kVK_ANSI_Z (Я)
    43: "settings",    # kVK_ANSI_Comma (Б)
}

_CHAR_ACTIONS: dict[str, str] = {
    "a": "select_all", "A": "select_all", "ф": "select_all", "Ф": "select_all", "\x01": "select_all",
    "c": "copy",       "C": "copy",       "с": "copy",       "С": "copy",       "\x03": "copy",
    "v": "paste",      "V": "paste",      "м": "paste",      "М": "paste",      "\x16": "paste",
    "x": "cut",        "X": "cut",        "ч": "cut",        "Ч": "cut",        "\x18": "cut",
    "z": "undo",       "Z": "undo",       "я": "undo",       "Я": "undo",       "\x1a": "undo",
    ",": "settings",   "б": "settings",   "Б": "settings",
}

_KEYSYM_ACTIONS: dict[str, str] = {
    "a": "select_all", "cyrillic_ef": "select_all",
    "c": "copy",       "cyrillic_es": "copy",
    "v": "paste",      "cyrillic_em": "paste",
    "x": "cut",        "cyrillic_che": "cut",
    "z": "undo",       "cyrillic_ya": "undo",
    "comma": "settings", "cyrillic_be": "settings",
}


def is_primary_modifier_pressed(state: int) -> bool:
    """
    Проверяет, зажат ли основной модификатор (Cmd на macOS, Ctrl на Windows/Linux),
    отсекая AltGr (Ctrl+Alt на Windows) и обычный набор текста.
    """
    if IS_MAC:
        # В Tk на macOS Command = 0x8 (Mod1); игнорируем, если одновременно зажат Ctrl (0x4)
        return bool(state & 0x0008) and not bool(state & 0x0004)
    if IS_WIN:
        # В Tk на Windows Control = 0x4; AltGr передаёт Ctrl+Alt (0x20000 / 0x8)
        has_ctrl = bool(state & 0x0004)
        has_alt = bool(state & 0x20000) or bool(state & 0x0008)
        return has_ctrl and not has_alt
    # Linux / X11: Control = 0x4, Alt = 0x8
    return bool(state & 0x0004) and not bool(state & 0x0008)


def resolve_shortcut_action(event: object) -> str | None:
    """
    Определяет логическое действие ('paste', 'copy', 'cut', 'select_all', 'undo', 'settings')
    по событию Tk <KeyPress> независимо от текущей раскладки клавиатуры.
    Возвращает None, если это обычный ввод текста или не наша горячая клавиша.
    """
    state = int(getattr(event, "state", 0) or 0)
    if not is_primary_modifier_pressed(state):
        return None

    keycode = int(getattr(event, "keycode", 0) or 0)
    if IS_WIN:
        action = _WIN_VK_ACTIONS.get(keycode)
        if action:
            return action
    elif IS_MAC:
        # В Tk на macOS аппаратный keycode может лежать в старшем байте (vk << 24) или напрямую
        mac_vk = (keycode >> 24) & 0xFF if keycode > 0xFFFF else keycode
        action = _MAC_VK_ACTIONS.get(mac_vk)
        if action:
            return action

    char = str(getattr(event, "char", "") or "")
    if char in _CHAR_ACTIONS:
        return _CHAR_ACTIONS[char]

    keysym = str(getattr(event, "keysym", "") or "").lower()
    if keysym in _KEYSYM_ACTIONS:
        return _KEYSYM_ACTIONS[keysym]

    return None


def bind_cross_platform_shortcuts(
    root: tk.Misc,
    on_action: Callable[[str, tk.Event], str | None],
    entry_widgets: list[tk.Misc] | None = None,
) -> None:
    """
    Вешает безопасный обработчик <KeyPress>, не зависящий от раскладки клавиатуры.
    Привязывается к полям ввода (до классовых биндов Entry, чтобы избежать двойной
    вставки на английской раскладке) и глобально через bind_all.
    """
    def _handler(event: tk.Event) -> str | None:
        action = resolve_shortcut_action(event)
        if not action:
            return None
        return on_action(action, event)

    for widget in entry_widgets or []:
        widget.bind("<KeyPress>", _handler, add="+")
        inner = getattr(widget, "_entry", None)
        if inner is not None and inner is not widget:
            inner.bind("<KeyPress>", _handler, add="+")

    root.bind_all("<KeyPress>", _handler, add="+")


def attach_entry_context_menu(
    entry_widget: tk.Misc,
    on_paste: Callable[[], object],
    on_select_all: Callable[[], object],
) -> None:
    """Добавляет нативное контекстное меню (ПКМ) для поля ввода на Windows и macOS."""
    inner = getattr(entry_widget, "_entry", entry_widget)
    menu = tk.Menu(inner, tearoff=0)
    menu.add_command(label="Вставить", command=on_paste)
    menu.add_command(label="Копировать", command=lambda: inner.event_generate("<<Copy>>"))
    menu.add_command(label="Вырезать", command=lambda: inner.event_generate("<<Cut>>"))
    menu.add_separator()
    menu.add_command(label="Выделить всё", command=on_select_all)

    def _popup(event: tk.Event) -> str:
        try:
            inner.focus_set()
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass
        return "break"

    btn_event = "<Button-2>" if IS_MAC else "<Button-3>"
    inner.bind(btn_event, _popup, add="+")
    if IS_MAC:
        inner.bind("<Control-Button-1>", _popup, add="+")

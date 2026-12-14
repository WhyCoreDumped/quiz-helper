"""Ubuntu system tray / AppIndicator widget with optional X11 global hotkeys."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator
except ValueError:
    gi.require_version("AppIndicator3", "0.1")
    from gi.repository import AppIndicator3 as AppIndicator

from gi.repository import Gdk, GLib, Gtk

from ask_gemini import ENV_PATH, load_env_file
from materials_index import get_index_status, sync_index

BASE_DIR = Path(__file__).resolve().parent
ASK_SCRIPT = BASE_DIR / "ask_gemini.py"
ANSWER_PATH = Path("/tmp/quiz_answer.txt")
TOPIC_PATH = Path("/tmp/quiz_topic.txt")
MATERIALS_DIR_PATH = Path("/tmp/quiz_materials_dir.txt")
TRIGGER_PATH = Path("/tmp/quiz_trigger")
TOGGLE_TRIGGER_PATH = Path("/tmp/quiz_toggle")
LOG_PATH = Path("/tmp/quiz_helper.log")
PID_PATH = Path("/tmp/quiz_menubar.pid")

MAX_TITLE_LEN = 12
TOPIC_PRESETS: list[tuple[str, str]] = [
    ("Auto (dowolny)", ""),
]

BAR_STATUS_SYMBOLS = {
    "?": "-2",
    "…": "-1",
}

PYNPUT_MODIFIERS = {
    "ctrl": "<ctrl>",
    "control": "<ctrl>",
    "alt": "<alt>",
    "opt": "<alt>",
    "option": "<alt>",
    "shift": "<shift>",
    "super": "<cmd>",
    "cmd": "<cmd>",
    "command": "<cmd>",
}


def format_bar_title(answer: str) -> str:
    """Keep indicator title short, map status symbols, and always end with '°C'."""
    clean = " ".join(answer.split()) or "?"
    mapped = BAR_STATUS_SYMBOLS.get(clean, clean)
    formatted = mapped if mapped.endswith("°C") else f"{mapped}°C"
    if len(formatted) <= MAX_TITLE_LEN:
        return formatted
    return formatted[: MAX_TITLE_LEN - 2] + "…°C"


def _to_pynput_hotkey(spec: str) -> str | None:
    """Convert hotkey spec like 'ctrl+alt+q' or 'ctrl+f8' to pynput format."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        return None
    converted: list[str] = []
    for mod in parts[:-1]:
        mapped = PYNPUT_MODIFIERS.get(mod)
        if not mapped:
            return None
        converted.append(mapped)
    key = parts[-1]
    if len(key) > 1 and not key.startswith("<"):
        key = f"<{key}>"
    converted.append(key)
    return "+".join(converted)


def _copy_to_clipboard(text: str) -> None:
    """Copy text using Wayland/X11 CLI tools with Gtk.Clipboard fallback."""
    is_wayland = (
        os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
        or bool(os.environ.get("WAYLAND_DISPLAY"))
    )
    if is_wayland and shutil.which("wl-copy"):
        subprocess.run(["wl-copy"], input=text, text=True, check=False)
    elif shutil.which("xclip"):
        subprocess.run(["xclip", "-selection", "clipboard"], input=text, text=True, check=False)
    elif shutil.which("xsel"):
        subprocess.run(["xsel", "--clipboard", "--input"], input=text, text=True, check=False)

    def _gtk_copy() -> bool:
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text(text, -1)
        clipboard.store()
        return False

    GLib.idle_add(_gtk_copy)


def _show_info_dialog(title: str, message: str) -> None:
    """Display an informational dialog via zenity or Gtk.MessageDialog."""
    if shutil.which("zenity"):
        subprocess.run(
            ["zenity", "--info", "--title", title, "--text", message, "--no-markup"],
            capture_output=True,
            text=True,
            check=False,
        )
        return

    def _gtk_dialog() -> bool:
        dialog = Gtk.MessageDialog(
            flags=0,
            message_type=Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.OK,
            text=title,
        )
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()
        return False

    GLib.idle_add(_gtk_dialog)


class QuizTrayApp:
    """Ubuntu AppIndicator tray app showing the latest answer written by ask_gemini.py."""

    def __init__(self) -> None:
        load_env_file(ENV_PATH)

        self.last_value: str | None = None
        self.last_topic: str | None = None
        self.last_materials_dir: str | None = None
        self.materials_status_text: str | None = None
        self._poll_count: int = 0
        self.full_answer: str = "?"
        self._visible: bool = True
        self._updating_topic_ui: bool = False
        self._dialog_lock = threading.Lock()
        self._index_lock = threading.Lock()
        self._hotkey_listener = None

        self.indicator = AppIndicator.Indicator.new(
            "quiz-helper",
            "weather-overcast-symbolic",
            AppIndicator.IndicatorCategory.APPLICATION_STATUS,
        )
        self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        self.indicator.set_label(format_bar_title("?"), "")

        self.menu = Gtk.Menu()

        self.full_answer_item = Gtk.MenuItem(label="Odp: ?")
        self.full_answer_item.connect("activate", self.show_full_answer)
        self.menu.append(self.full_answer_item)
        self.menu.append(Gtk.SeparatorMenuItem())

        check_item = Gtk.MenuItem(label="Sprawdź teraz")
        check_item.connect("activate", self.check_now)
        self.menu.append(check_item)

        self.topic_menu_item = Gtk.MenuItem(label="Temat: Auto (dowolny)")
        self.topic_submenu = Gtk.Menu()
        self.topic_menu_item.set_submenu(self.topic_submenu)
        self.preset_items: dict[str, Gtk.CheckMenuItem] = {}

        for label, value in TOPIC_PRESETS:
            item = Gtk.CheckMenuItem(label=label)
            item.connect("toggled", self._on_preset_toggled, label, value)
            self.preset_items[label] = item
            self.topic_submenu.append(item)

        self.topic_submenu.append(Gtk.SeparatorMenuItem())
        self.custom_topic_item = Gtk.CheckMenuItem(label="Własny temat...")
        self.custom_topic_item.connect("toggled", self._on_custom_topic_toggled)
        self.topic_submenu.append(self.custom_topic_item)
        self.menu.append(self.topic_menu_item)

        self.materials_menu_item = Gtk.MenuItem(label="Materiały: Brak")
        self.materials_submenu = Gtk.Menu()
        self.materials_menu_item.set_submenu(self.materials_submenu)

        self.materials_status_item = Gtk.MenuItem(label="Brak wybranego folderu")
        self.materials_status_item.set_sensitive(False)
        self.materials_submenu.append(self.materials_status_item)
        self.materials_submenu.append(Gtk.SeparatorMenuItem())

        for label, handler in (
            ("Wybierz folder...", self.choose_materials_dir),
            ("Przygotuj materiały", self.prepare_materials),
            ("Przebuduj od zera", self.reindex_materials),
            ("Wyczyść materiały", self.clear_materials_dir),
        ):
            item = Gtk.MenuItem(label=label)
            item.connect("activate", handler)
            self.materials_submenu.append(item)
        self.menu.append(self.materials_menu_item)

        clear_item = Gtk.MenuItem(label="Wyczyść")
        clear_item.connect("activate", self.clear_answer)
        self.menu.append(clear_item)

        err_item = Gtk.MenuItem(label="Ostatni błąd")
        err_item.connect("activate", self.show_last_error)
        self.menu.append(err_item)

        self.menu.append(Gtk.SeparatorMenuItem())
        quit_item = Gtk.MenuItem(label="Zakończ")
        quit_item.connect("activate", lambda _: Gtk.main_quit())
        self.menu.append(quit_item)

        self.menu.show_all()
        self.indicator.set_menu(self.menu)

        self.sync_topic_checkmarks()
        self.sync_materials_label()
        self._setup_hotkeys()
        GLib.timeout_add(200, self.poll_state)

    def _setup_hotkeys(self) -> None:
        """Register global hotkeys on X11 via pynput (Wayland uses OS shortcuts)."""
        is_wayland = (
            os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
            or bool(os.environ.get("WAYLAND_DISPLAY"))
        )
        if is_wayland:
            return
        check_spec = os.environ.get("HOTKEY_CHECK", "ctrl+alt+q").strip()
        toggle_spec = os.environ.get("HOTKEY_TOGGLE", "ctrl+alt+h").strip()

        bindings: dict[str, object] = {}
        check_key = _to_pynput_hotkey(check_spec)
        toggle_key = _to_pynput_hotkey(toggle_spec)
        if check_key:
            bindings[check_key] = lambda: GLib.idle_add(self._hotkey_check)
        if toggle_key:
            bindings[toggle_key] = lambda: GLib.idle_add(self.toggle_visibility)
        if not bindings:
            return

        try:
            from pynput import keyboard

            self._hotkey_listener = keyboard.GlobalHotKeys(bindings)
            self._hotkey_listener.daemon = True
            self._hotkey_listener.start()
        except Exception:
            self._hotkey_listener = None

    def _hotkey_check(self) -> bool:
        if self._visible:
            self.check_now(None)
        return False

    def toggle_visibility(self) -> bool:
        self._visible = not self._visible
        status = (
            AppIndicator.IndicatorStatus.ACTIVE
            if self._visible
            else AppIndicator.IndicatorStatus.PASSIVE
        )
        self.indicator.set_status(status)
        return False

    def _current_materials_dir(self) -> str:
        if MATERIALS_DIR_PATH.exists():
            return MATERIALS_DIR_PATH.read_text(encoding="utf-8").strip()
        return os.environ.get("MATERIALS_DIR", "").strip()

    def _on_preset_toggled(self, widget: Gtk.CheckMenuItem, label: str, value: str) -> None:
        if self._updating_topic_ui:
            return
        if widget.get_active():
            self.set_topic(label, value)
        else:
            self.sync_topic_checkmarks()

    def _on_custom_topic_toggled(self, widget: Gtk.CheckMenuItem) -> None:
        if self._updating_topic_ui:
            return
        self.set_custom_topic(widget)

    def sync_topic_checkmarks(self) -> None:
        current = TOPIC_PATH.read_text(encoding="utf-8").strip() if TOPIC_PATH.exists() else ""
        if current == self.last_topic:
            return
        self.last_topic = current

        self._updating_topic_ui = True
        try:
            matched_label = None
            for label, value in TOPIC_PRESETS:
                is_active = value == current
                self.preset_items[label].set_active(is_active)
                if is_active:
                    matched_label = label

            if matched_label:
                self.custom_topic_item.set_active(False)
                self.topic_menu_item.set_label(f"Temat: {matched_label}")
            else:
                self.custom_topic_item.set_active(True)
                short = current[:24] + ("…" if len(current) > 24 else "")
                self.topic_menu_item.set_label(f"Temat: {short}")
        finally:
            self._updating_topic_ui = False

    def _refresh_materials_status(self, folder_str: str) -> None:
        if not folder_str:
            self.materials_status_text = "Brak wybranego folderu"
            return
        folder = Path(folder_str).expanduser()
        if not folder.is_dir():
            self.materials_status_text = "Folder nie istnieje"
            return
        stats = get_index_status(folder)
        if stats is None:
            self.materials_status_text = "Nieprzygotowane (kliknij Przygotuj)"
        else:
            self.materials_status_text = (
                f"Gotowe: {stats.total_files} plików | {stats.total_chunks} fragm."
            )

    def sync_materials_label(self) -> None:
        current = self._current_materials_dir()
        if current != self.last_materials_dir:
            self.last_materials_dir = current
            if not current:
                self.materials_menu_item.set_label("Materiały: Brak")
            else:
                folder_name = Path(current).name or current
                short = folder_name[:22] + ("…" if len(folder_name) > 22 else "")
                self.materials_menu_item.set_label(f"Materiały: {short}")
            if not self._index_lock.locked():
                self._refresh_materials_status(current)
        elif current and not self._index_lock.locked() and (self._poll_count % 10 == 0):
            self._refresh_materials_status(current)

        if self.materials_status_text is not None:
            self.materials_status_item.set_label(self.materials_status_text)

    def _index_in_background(self, folder: Path, force_rebuild: bool = False) -> None:
        if not self._index_lock.acquire(blocking=False):
            return
        self.materials_status_text = "Przygotowuję materiały…"

        def worker() -> None:
            try:
                _, stats = sync_index(folder, force_rebuild=force_rebuild)
                self.materials_status_text = (
                    f"Gotowe: {stats.total_files} plików | {stats.total_chunks} fragm."
                )
            except Exception as exc:
                self.materials_status_text = f"Błąd indeksu: {exc}"
            finally:
                self._index_lock.release()

        threading.Thread(target=worker, daemon=True).start()

    def choose_materials_dir(self, _) -> None:
        if not self._dialog_lock.acquire(blocking=False):
            return

        def picker_worker() -> None:
            try:
                if shutil.which("zenity"):
                    proc = subprocess.run(
                        [
                            "zenity",
                            "--file-selection",
                            "--directory",
                            "--title=Wybierz folder z materiałami (PDF, PPTX, DOC, DOCX, MD, TXT):",
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if proc.returncode == 0:
                        chosen = proc.stdout.strip().rstrip("/")
                        if chosen:
                            MATERIALS_DIR_PATH.write_text(chosen, encoding="utf-8")
                            self.last_materials_dir = None
                else:
                    def _gtk_chooser() -> bool:
                        dialog = Gtk.FileChooserDialog(
                            title="Wybierz folder z materiałami",
                            action=Gtk.FileChooserAction.SELECT_FOLDER,
                        )
                        dialog.add_buttons(
                            Gtk.STOCK_CANCEL,
                            Gtk.ResponseType.CANCEL,
                            Gtk.STOCK_OPEN,
                            Gtk.ResponseType.OK,
                        )
                        if dialog.run() == Gtk.ResponseType.OK:
                            chosen = dialog.get_filename()
                            if chosen:
                                MATERIALS_DIR_PATH.write_text(chosen, encoding="utf-8")
                                self.last_materials_dir = None
                        dialog.destroy()
                        return False

                    GLib.idle_add(_gtk_chooser)
            finally:
                self._dialog_lock.release()

        threading.Thread(target=picker_worker, daemon=True).start()

    def prepare_materials(self, _) -> None:
        current = self._current_materials_dir()
        if not current:
            return
        self._index_in_background(Path(current), force_rebuild=False)

    def reindex_materials(self, _) -> None:
        current = self._current_materials_dir()
        if not current:
            return
        self._index_in_background(Path(current), force_rebuild=True)

    def clear_materials_dir(self, _) -> None:
        MATERIALS_DIR_PATH.write_text("", encoding="utf-8")
        self.materials_status_text = None
        self.last_materials_dir = None
        self.sync_materials_label()

    def set_topic(self, label: str, value: str) -> None:
        TOPIC_PATH.write_text(value, encoding="utf-8")
        self.sync_topic_checkmarks()

    def set_custom_topic(self, _) -> None:
        if not self._dialog_lock.acquire(blocking=False):
            return

        current = TOPIC_PATH.read_text(encoding="utf-8").strip() if TOPIC_PATH.exists() else ""

        def prompt_worker() -> None:
            try:
                if shutil.which("zenity"):
                    proc = subprocess.run(
                        [
                            "zenity",
                            "--entry",
                            "--title=Własny kontekst / przedmiot",
                            "--text=Podaj krótki opis tematu (zostaw puste dla trybu Auto):",
                            f"--entry-text={current}",
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if proc.returncode == 0:
                        TOPIC_PATH.write_text(proc.stdout.strip(), encoding="utf-8")
                self.last_topic = None
            finally:
                self._dialog_lock.release()

        threading.Thread(target=prompt_worker, daemon=True).start()

    def poll_state(self) -> bool:
        self._poll_count += 1
        if TRIGGER_PATH.exists():
            TRIGGER_PATH.unlink(missing_ok=True)
            self.check_now(None)
        if TOGGLE_TRIGGER_PATH.exists():
            TOGGLE_TRIGGER_PATH.unlink(missing_ok=True)
            self.toggle_visibility()
        self.sync_topic_checkmarks()
        self.sync_materials_label()
        if ANSWER_PATH.exists():
            value = ANSWER_PATH.read_text(encoding="utf-8").strip() or "?"
            if value != self.last_value:
                self.last_value = value
                self.full_answer = value
                self.indicator.set_label(format_bar_title(value), "")
                preview = value if len(value) <= 45 else value[:44] + "…"
                self.full_answer_item.set_label(f"Odp: {preview}")
        return True

    def check_now(self, _) -> None:
        subprocess.Popen([sys.executable, str(ASK_SCRIPT)])

    def clear_answer(self, _) -> None:
        check_pid = Path("/tmp/quiz_check.pid")
        if check_pid.exists():
            try:
                pgid = int(check_pid.read_text(encoding="utf-8").strip())
                if pgid > 0:
                    os.killpg(pgid, signal.SIGKILL)
            except (ValueError, ProcessLookupError, PermissionError):
                pass
            finally:
                check_pid.unlink(missing_ok=True)
        ANSWER_PATH.write_text("?", encoding="utf-8")

    def show_last_error(self, _) -> None:
        if LOG_PATH.exists():
            msg = LOG_PATH.read_text(encoding="utf-8").strip() or "Brak błędów."
        else:
            msg = "Brak błędów."
        threading.Thread(
            target=_show_info_dialog,
            args=("Quiz Helper — log", msg),
            daemon=True,
        ).start()

    def show_full_answer(self, _) -> None:
        text = self.full_answer
        _copy_to_clipboard(text)
        threading.Thread(
            target=_show_info_dialog,
            args=("Pełna odpowiedź", f"{text}\n\n(Skopiowano do schowka)"),
            daemon=True,
        ).start()


def main() -> None:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    PID_PATH.write_text(str(os.getpid()), encoding="utf-8")
    try:
        QuizTrayApp()
        Gtk.main()
    finally:
        PID_PATH.unlink(missing_ok=True)


if __name__ == "__main__":
    main()

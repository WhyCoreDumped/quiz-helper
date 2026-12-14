"""Capture a silent screenshot and query Antigravity CLI (subscription quota) for the answer."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from materials_index import ocr_image_path, render_pdf_hit_images, search_materials

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
SHOT_PATH = Path("/tmp/quiz_shot.jpg")
ANSWER_PATH = Path("/tmp/quiz_answer.txt")
TOPIC_PATH = Path("/tmp/quiz_topic.txt")
MATERIALS_DIR_PATH = Path("/tmp/quiz_materials_dir.txt")
LOG_PATH = Path("/tmp/quiz_helper.log")
CHECK_PID_PATH = Path("/tmp/quiz_check.pid")

DEFAULT_AGY_CANDIDATES = (
    Path.home() / ".local" / "bin" / "agy",
    Path("/usr/local/bin/agy"),
    Path("/usr/bin/agy"),
    Path("/home/linuxbrew/.linuxbrew/bin/agy"),
)
DEFAULT_MODEL = "gemini-4-hydrogen-medium"
DEFAULT_TIMEOUT_SECONDS = 0

JSON_SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {
            "answer": {
                "type": "string",
                "description": (
                    "WYŁĄCZNIE najkrótsza poprawna odpowiedź: domyślnie numer pozycji "
                    "1, 2, 3, 4... (lub np. 1, 3 przy wielokrotnym wyborze) dla opcji w "
                    "kolumnie lub wierszu — zamiast liter A/B/C/D i zamiast słów Tak/Nie; "
                    "tylko gdy układ jest niejednoznaczny (np. siatka 2x2) lub brak opcji "
                    "(pytanie otwarte) — podaj literę (A, B, C...) albo najkrótszą "
                    "jednoznaczną odpowiedź słowną/liczbową. Bez kropki i bez wyjaśnień."
                ),
            }
        },
        "required": ["answer"],
    },
    ensure_ascii=False,
)


def load_env_file(path: Path) -> None:
    """Load KEY=VALUE pairs from a .env file into os.environ if unset."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def stop_previous_check() -> None:
    """Terminate an older ask_gemini process group if still running."""
    if not CHECK_PID_PATH.exists():
        return
    try:
        old_pgid = int(CHECK_PID_PATH.read_text(encoding="utf-8").strip())
        if old_pgid > 0 and old_pgid != os.getpid():
            os.killpg(old_pgid, signal.SIGKILL)
    except (ValueError, ProcessLookupError, PermissionError):
        pass
    finally:
        CHECK_PID_PATH.unlink(missing_ok=True)


def resolve_agy_bin() -> str:
    """Locate the agy CLI executable even in minimal launch environments."""
    configured = os.environ.get("AGY_BIN", "").strip()
    if configured:
        return str(Path(configured).expanduser())
    found = shutil.which("agy")
    if found:
        return found
    for candidate in DEFAULT_AGY_CANDIDATES:
        if candidate.exists():
            return str(candidate)
    raise FileNotFoundError(
        "Nie znaleziono polecenia 'agy'. Zainstaluj Antigravity CLI albo ustaw AGY_BIN w pliku .env."
    )


def resolve_topic() -> str:
    """Return active topic context from TOPIC_PATH or QUIZ_TOPIC env var."""
    if TOPIC_PATH.exists():
        topic = TOPIC_PATH.read_text(encoding="utf-8").strip()
        if topic:
            return topic
    return os.environ.get("QUIZ_TOPIC", "").strip()


def resolve_materials_dir() -> Path | None:
    """Return active materials directory from MATERIALS_DIR_PATH or MATERIALS_DIR env var."""
    raw = ""
    if MATERIALS_DIR_PATH.exists():
        raw = MATERIALS_DIR_PATH.read_text(encoding="utf-8").strip()
    if not raw:
        raw = os.environ.get("MATERIALS_DIR", "").strip()
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    return candidate if candidate.is_dir() else None


def build_materials_context(image_path: Path) -> tuple[str, list[tuple[str, Path]]]:
    """OCR image_path, search materials, and render top matching visual PDF slides."""
    for old_ref in Path("/tmp").glob("quiz_ref_*.jpg"):
        old_ref.unlink(missing_ok=True)

    materials_dir = resolve_materials_dir()
    if materials_dir is None:
        return "", []
    try:
        ocr_text = ocr_image_path(image_path)
        if not ocr_text:
            return "", []
        hits = search_materials(materials_dir, ocr_text, limit=6, max_total_chars=6000)
    except Exception:
        return "", []

    if not hits:
        return "", []

    sections = [
        f"--- [{hit.source_label}] ---\n{hit.content}"
        for hit in hits
    ]
    ref_images = render_pdf_hit_images(hits, Path("/tmp"), max_images=2)
    return "\n\n".join(sections), ref_images


def normalize_answer(raw_answer: str) -> str:
    """Normalize option labels (A, B, TAK/NIE) while preserving word/phrase casing."""
    cleaned = raw_answer.splitlines()[0].strip().rstrip(".") if raw_answer else "?"
    if not cleaned:
        return "?"
    if re.fullmatch(
        r"(?:[A-Za-z]|\d+)(?:\s*,\s*(?:[A-Za-z]|\d+))*|tak|nie|true|false",
        cleaned,
        re.IGNORECASE,
    ):
        return cleaned.upper()
    return cleaned


def _parse_screen_region() -> tuple[int, int, int, int] | None:
    raw = os.environ.get("SCREEN_REGION", "").strip()
    if not raw:
        return None
    parts = [int(p.strip()) for p in raw.split(",")]
    if len(parts) != 4:
        raise ValueError("SCREEN_REGION musi mieć format: x,y,szerokosc,wysokosc")
    x, y, w, h = parts
    if w <= 0 or h <= 0:
        raise ValueError("Szerokość i wysokość SCREEN_REGION muszą być dodatnie.")
    return x, y, w, h


def _capture_via_xdg_portal(dest_png: Path, timeout_ms: int = 15000) -> bool:
    """Capture screen via org.freedesktop.portal.Screenshot (GNOME/KDE Wayland)."""
    try:
        from urllib.parse import unquote, urlparse

        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
    except Exception:
        return False

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    token = f"quiz_helper_{os.getpid()}"
    sender = bus.get_unique_name().lstrip(":").replace(".", "_")
    expected_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

    loop = GLib.MainLoop()
    result: dict[str, str | int] = {"code": -1, "uri": ""}

    def on_response(_conn, _sender, _obj_path, _iface, _signal, params, _user_data) -> None:
        code, details = params.unpack()
        result["code"] = code
        result["uri"] = details.get("uri", "")
        loop.quit()

    sub_id = bus.signal_subscribe(
        "org.freedesktop.portal.Desktop",
        "org.freedesktop.portal.Request",
        "Response",
        expected_path,
        None,
        Gio.DBusSignalFlags.NONE,
        on_response,
        None,
    )
    timeout_id = GLib.timeout_add(timeout_ms, loop.quit)
    try:
        options = {
            "handle_token": GLib.Variant("s", token),
            "interactive": GLib.Variant("b", False),
        }
        bus.call_sync(
            "org.freedesktop.portal.Desktop",
            "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Screenshot",
            "Screenshot",
            GLib.Variant("(sa{sv})", ("", options)),
            GLib.VariantType("(o)"),
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )
        loop.run()
    except Exception:
        return False
    finally:
        GLib.source_remove(timeout_id)
        bus.signal_unsubscribe(sub_id)

    if result["code"] != 0 or not result["uri"]:
        return False
    src_path = Path(unquote(urlparse(str(result["uri"])).path))
    if not src_path.is_file():
        return False
    shutil.move(str(src_path), str(dest_png))
    return True


def _capture_raw_image(tmp_png: Path):
    """Capture full screen into a PIL Image using the best available Linux backend."""
    from PIL import Image

    is_wayland = (
        os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
        or bool(os.environ.get("WAYLAND_DISPLAY"))
    )

    if not is_wayland:
        try:
            import mss

            with mss.mss() as sct:
                monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                shot = sct.grab(monitor)
                return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        except Exception:
            pass

    cli_candidates: list[list[str]] = []
    if is_wayland:
        if shutil.which("grim"):
            proc = subprocess.run(["grim", str(tmp_png)], capture_output=True, text=True, check=False)
            if proc.returncode == 0 and tmp_png.is_file():
                with Image.open(tmp_png) as img:
                    return img.convert("RGB")
        if _capture_via_xdg_portal(tmp_png):
            with Image.open(tmp_png) as img:
                return img.convert("RGB")
        if shutil.which("gnome-screenshot"):
            cli_candidates.append(["gnome-screenshot", "-f", str(tmp_png)])
        if shutil.which("spectacle"):
            cli_candidates.append(["spectacle", "-b", "-n", "-o", str(tmp_png)])
    else:
        if shutil.which("scrot"):
            cli_candidates.append(["scrot", "-o", str(tmp_png)])
        if shutil.which("maim"):
            cli_candidates.append(["maim", str(tmp_png)])
        if shutil.which("gnome-screenshot"):
            cli_candidates.append(["gnome-screenshot", "-f", str(tmp_png)])
        if shutil.which("import"):
            cli_candidates.append(["import", "-window", "root", str(tmp_png)])

    for cmd in cli_candidates:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0 and tmp_png.is_file():
            with Image.open(tmp_png) as img:
                return img.convert("RGB")

    raise RuntimeError(
        "Nie udało się wykonać zrzutu ekranu. Zainstaluj gnome-screenshot / grim (Wayland) "
        "lub scrot / mss (X11), albo zezwól na zrzuty w portalu pulpitu."
    )


def capture_screenshot(output_path: Path) -> None:
    """Capture screen silently to output_path, optionally cropped to SCREEN_REGION."""
    tmp_png = output_path.with_suffix(".tmp.png")
    try:
        img = _capture_raw_image(tmp_png)
        region = _parse_screen_region()
        if region is not None:
            x, y, w, h = region
            img = img.crop((x, y, x + w, y + h))
        img.convert("RGB").save(output_path, format="JPEG", quality=92)
    finally:
        tmp_png.unlink(missing_ok=True)


def query_agy(image_path: Path) -> str:
    """Ask agy in print mode to read image_path, prioritizing local materials if present."""
    agy_bin = resolve_agy_bin()
    model_name = os.environ.get("AGY_MODEL", DEFAULT_MODEL).strip()
    effort = os.environ.get("AGY_EFFORT", "").strip()
    timeout_sec = int(os.environ.get("AGY_TIMEOUT", str(DEFAULT_TIMEOUT_SECONDS)).strip())
    topic = resolve_topic()
    materials_context, ref_images = build_materials_context(image_path)

    topic_hint = f" Dziedzina / kontekst pytania: {topic}." if topic else ""

    if ref_images:
        ref_list = "; ".join(f"{ref_path} ({label})" for label, ref_path in ref_images)
        ref_hint = (
            f" WAŻNE: Odczytaj także wyrenderowane strony ze slajdów narzędziem read_file, "
            f"ponieważ układ graficzny / tabela / rysunek na slajdzie rozstrzyga powiązania: {ref_list}."
        )
    else:
        ref_hint = ""

    if materials_context:
        materials_block = (
            "\n\n=== MATERIAŁY UŻYTKOWNIKA (PRIORYTET) ===\n"
            f"{materials_context}\n"
            "=== KONIEC MATERIAŁÓW ===\n"
        )
        strategy_hint = (
            "Najpierw dokładnie sprawdź sekcję MATERIAŁY UŻYTKOWNIKA poniżej"
            f"{' oraz wyrenderowane strony PDF' if ref_images else ''}. "
            "Jeśli fragmenty z materiałów zawierają odpowiedź lub wyraźnie na nią wskazują, "
            "oprzyj się na nich bezpośrednio i NIE używaj search_web. "
            "Dopiero jeśli w materiałach nie ma odpowiedzi albo są niewystarczające, "
            "odpowiedz z własnej wiedzy lub użyj search_web (maksymalnie 1–2 krótkie zapytania)."
        )
    else:
        materials_block = ""
        strategy_hint = (
            "Jeśli znasz odpowiedź od razu, odpowiedz bezpośrednio bez użycia search_web. "
            "Jeśli pytanie jest trudne lub specjalistyczne i potrzebujesz weryfikacji, "
            "możesz użyć search_web (maksymalnie 1–2 krótkie zapytania), po czym od razu zwróć wynik."
        )

    prompt = (
        f"Odczytaj obraz {image_path} narzędziem read_file.{ref_hint} "
        f"{strategy_hint} "
        "Przeanalizuj pytanie lub zadanie testowe widoczne na obrazku."
        f"{topic_hint} "
        "W polu JSON 'answer' wpisz WYŁĄCZNIE najkrótszą poprawną odpowiedź według zasad formatu: "
        "1) Jeśli na ekranie są opcje wyboru w jednej kolumnie (od góry do dołu) lub w jednym wierszu (od lewej do prawej) — "
        "ZAWSZE podaj numer kolejnej pozycji: 1, 2, 3, 4... (albo np. 1, 3 przy wielokrotnym wyborze), "
        "ZAMIAST liter (A/B/C/D) i ZAMIAST słów (np. zamiast Tak/Nie lub nazwy opcji). "
        "2) Wyjątek: jeśli układ opcji jest siatką 2D (np. 2x2) i kolejność 1, 2, 3, 4 byłaby niejednoznaczna "
        "(nie wiadomo czy czytać wierszami czy kolumnami) — podaj wtedy literę opcji (A, B, C, D...), "
        "a jeśli brak liter, najkrótszą jednoznaczną nazwę tej opcji. "
        "3) Jeśli to pytanie otwarte lub uzupełnienie luki bez opcji wyboru — podaj samo brakujące słowo, "
        "phrasal verb lub wartość liczbową. "
        "Bez kropki i bez żadnego wyjaśnienia."
        f"{materials_block}"
    )

    cmd = [
        agy_bin,
        "-p",
        prompt,
        "--model",
        model_name,
        "--disable-slash-commands",
        "--dangerously-skip-permissions",
        "--output-format",
        "json",
        "--json-schema",
        JSON_SCHEMA,
    ]
    if timeout_sec > 0:
        cmd.extend(["--print-timeout", f"{timeout_sec}s"])
    if effort:
        cmd.extend(["--effort", effort])

    proc = subprocess.Popen(
        cmd,
        cwd="/tmp",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        comm_timeout = (timeout_sec + 5) if timeout_sec > 0 else None
        stdout, stderr = proc.communicate(timeout=comm_timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        raise TimeoutError(f"Przekroczono limit czasu ({timeout_sec}s) oczekiwania na odpowiedź.")

    if proc.returncode != 0:
        err_msg = stderr.strip() or stdout.strip() or f"Exit code {proc.returncode}"
        raise RuntimeError(f"agy failed: {err_msg}")

    payload = json.loads(stdout)
    structured = payload.get("structured_output") or {}
    raw_answer = str(structured.get("answer") or payload.get("response") or "").strip()
    return normalize_answer(raw_answer)


def main() -> int:
    load_env_file(ENV_PATH)
    stop_previous_check()

    try:
        os.setsid()
    except PermissionError:
        pass
    CHECK_PID_PATH.write_text(str(os.getpgrp()), encoding="utf-8")

    ANSWER_PATH.write_text("…", encoding="utf-8")

    try:
        capture_screenshot(SHOT_PATH)
        answer = query_agy(SHOT_PATH)
        ANSWER_PATH.write_text(answer, encoding="utf-8")
        print(answer)
        return 0
    except Exception as exc:
        ANSWER_PATH.write_text("!", encoding="utf-8")
        LOG_PATH.write_text(f"{type(exc).__name__}: {exc}\n", encoding="utf-8")
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        CHECK_PID_PATH.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())

# Quiz Helper (Ubuntu Top Bar / AppIndicator)

Lekki asystent na górny pasek Ubuntu (GNOME AppIndicator) do szybkiego sprawdzania pytań testowych i fiszek (np. Anki, testy ćwiczebne) za pomocą cichego zrzutu ekranu, lokalnej bazy materiałów z kursu (mini-RAG) oraz modeli Gemini uruchamianych przez zalogowane CLI **Antigravity (`agy`)** — bez osobnych kluczy API.

## Możliwości
- **Wskaźnik na pasku zadań (`AyatanaAppIndicator3` / GTK3)** — pokazuje aktualny stan i krótką odpowiedź z automatycznym przycinaniem długich tekstów oraz podglądem pełnej odpowiedzi i kopiowaniem do schowka po kliknięciu:
  - `-2` — brak odpowiedzi od AI (stan początkowy / po wyczyszczeniu),
  - `-1` — oczekiwanie na odpowiedź AI,
  - `!` — błąd (szczegóły w `Ostatni błąd`),
  - pozostałe wartości (`1`, `2`, `1, 3`, `A`, `give up` itd.) — odpowiedź AI.
- **Spójny format odpowiedzi** — dla list opcji (kolumna/wiersz) preferuje numer pozycji (`1, 2, 3, 4...` lub `1, 3`), a przy niejednoznacznych siatkach 2×2 lub pytaniach otwartych wraca do litery (`A, B...`) albo najkrótszej odpowiedzi słownej.
- **Lokalne materiały z kursu (PDF, PPTX, DOC, DOCX, MD, TXT)** — opcjonalny folder z wykładami indeksowany przyrostowo do czystego Markdowna i bazy **SQLite FTS5** w `.cache/`.
  - Przed pytaniem lokalny **Tesseract OCR** (`pol+eng`) odczytuje treść ze zrzutu i wybiera najlepiej dopasowane strony/slajdy (priorytet przed `search_web`).
  - Dla stron PDF zawierających rysunki/diagramy renderowany jest także podgląd slajdu jako obrazek referencyjny dla modelu.
- **Kontekst tematyczny** — tryb `Auto (dowolny)` lub `Własny temat...` ustawiany bezpośrednio z menu.

---

## Wymagania (Ubuntu)
- **Ubuntu 22.04 / 24.04+** (GNOME Wayland lub X11)
- **Python 3.11+** (systemowy `/usr/bin/python3`)
- Zalogowane **[Antigravity CLI (`agy`)](https://antigravity.google/)** (`agy login`)
- Pakiety systemowe:
  ```bash
  sudo apt update
  sudo apt install -y \
    python3-venv python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 \
    tesseract-ocr tesseract-ocr-pol zenity \
    gnome-screenshot wl-clipboard xclip antiword
  ```
  *(Na Ubuntu GNOME upewnij się, że rozszerzenie `ubuntu-appindicators@ubuntu.com` jest włączone — domyślnie jest aktywne.)*

---

## Instalacja

```bash
/usr/bin/python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
chmod +x *.sh
```

> Flaga `--system-site-packages` pozwala użyć systemowego `python3-gi` (`PyGObject` + `AyatanaAppIndicator3`) wewnątrz `.venv` bez kompilacji z kodu źródłowego.

---

## Skróty klawiszowe (Wayland vs X11)

- **Sesja Wayland (domyślna na Ubuntu):** ze względów bezpieczeństwa Wayland blokuje globalny podsłuch klawiatury w tle. Ustaw własny skrót systemowy w **Ustawienia → Klawiatura → Skróty klawiszowe → Własne skróty**:
  - Nazwa: `Quiz Helper — sprawdź`
  - Polecenie: `/pelna/sciezka/do/quiz-helper-main/run_check.sh`
  - Skrót: np. `Ctrl+Alt+Q` (lub `Super+§`)
- **Sesja X11:** działają wbudowane skróty przez `pynput` (`HOTKEY_CHECK`, `HOTKEY_TOGGLE` w `.env`, domyślnie `ctrl+alt+q` i `ctrl+alt+h`).

---

## Użycie

### Start / Stop / Przełączenie widgetu
```bash
./start_menubar.sh    # uruchamia widget w tle (odpięty od terminala)
./stop_menubar.sh     # zatrzymuje widget
./toggle_menubar.sh   # przełącza start/stop
```
Możesz też kliknąć **`Sprawdź teraz`** bezpośrednio w menu widgetu lub uruchomić `./run_check.sh`.

### Praca z własnymi materiałami
Folder z materiałami (`.pdf`, `.pptx`, `.doc`, `.docx`, `.md`, `.txt`) możesz wskazać z menu widgetu (**`Materiały` → `Wybierz folder...`**) lub ustawić `MATERIALS_DIR` w `.env`.

- **Przygotowanie z góry (przed pierwszym pytaniem):**
  - z menu widgetu kliknij **`Materiały` → `Przygotuj materiały`**, albo
  - w terminalu uruchom:
    ```bash
    ./prepare_materials.sh /sciezka/do/materialow
    ```
  *(Opcjonalnie z flagą `--rebuild`, aby przebudować cache od zera.)*

### Sprawdzenie modeli i limitów subskrypcji
```bash
./.venv/bin/python list_models.py
```

---

## Konfiguracja (`.env`)
Wszystkie opcje są opisane w [`.env.example`](.env.example):

| Zmienna | Domyślnie | Opis |
| --- | --- | --- |
| `AGY_MODEL` | `gemini-4-hydrogen-medium` | Model z subskrypcji `agy` |
| `AGY_TIMEOUT` | `0` | Limit czasu w sekundach (`0` = bez limitu) |
| `AGY_BIN` | auto (`PATH` / `~/.local/bin/agy`) | Ścieżka do pliku wykonywalnego `agy` |
| `HOTKEY_CHECK` | `ctrl+alt+q` | Globalny skrót sprawdzania pytania (X11) |
| `HOTKEY_TOGGLE` | `ctrl+alt+h` | Globalny skrót pokazywania/ukrywania widgetu (X11) |
| `QUIZ_TOPIC` | *(puste)* | Domyślny kontekst tematyczny (nadpisywany z menu) |
| `MATERIALS_DIR` | *(puste)* | Domyślny folder z materiałami (nadpisywany z menu) |
| `SCREEN_REGION` | *(puste)* | Opcjonalny wycinek ekranu `x,y,szerokosc,wysokosc` |

---

## Struktura projektu
- [`menubar_app.py`](menubar_app.py) — aplikacja paska zadań (`AyatanaAppIndicator3` / GTK3) i obsługa skrótów X11 (`pynput`)
- [`ask_gemini.py`](ask_gemini.py) — zrzut ekranu (Wayland/X11), wyszukiwanie w materiałach i wywołanie `agy -p`
- [`materials_index.py`](materials_index.py) — ekstrakcja tekstu (`.pdf`, `.pptx`, `.doc`, `.docx`, `.md`, `.txt`), Tesseract OCR, indeks SQLite FTS5 i renderowanie stron PDF
- [`prepare_materials.py`](prepare_materials.py) / [`prepare_materials.sh`](prepare_materials.sh) — osobne przygotowanie i konwersja materiałów z CLI
- [`list_models.py`](list_models.py) — podgląd dostępnych modeli i użycia subskrypcji (`agy models`, `agy usage`)
- [`run_check.sh`](run_check.sh), [`start_menubar.sh`](start_menubar.sh), [`stop_menubar.sh`](stop_menubar.sh), [`toggle_menubar.sh`](toggle_menubar.sh) — skrypty pomocnicze

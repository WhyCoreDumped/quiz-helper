# Quiz Helper (macOS Menu Bar)

Lekki asystent na górny pasek menu macOS do szybkiego sprawdzania pytań testowych i fiszek (np. Anki, testy ćwiczebne) za pomocą cichego zrzutu ekranu, lokalnej bazy materiałów z kursu (mini-RAG) oraz modeli Gemini uruchamianych przez zalogowane CLI **Antigravity (`agy`)** — bez osobnych kluczy API.

## Możliwości
- **Wskaźnik na pasku menu (`rumps`)** — pokazuje aktualny stan i krótką odpowiedź z automatycznym przycinaniem długich tekstów (żeby nie znikać za notchem) oraz podglądem pełnej odpowiedzi i kopiowaniem do schowka po kliknięciu:
  - `-2` — brak odpowiedzi od AI (stan początkowy / po wyczyszczeniu),
  - `-1` — oczekiwanie na odpowiedź AI,
  - `!` — błąd (szczegóły w `Ostatni błąd`),
  - pozostałe wartości (`1`, `2`, `1, 3`, `A`, `give up` itd.) — odpowiedź AI.
- **Spójny format odpowiedzi** — dla list opcji (kolumna/wiersz) preferuje numer pozycji (`1, 2, 3, 4...` lub `1, 3`), a przy niejednoznacznych siatkach 2×2 lub pytaniach otwartych wraca do litery (`A, B...`) albo najkrótszej odpowiedzi słownej.
- **Wbudowane globalne skróty klawiszowe (`Quartz CGEventTap`)** — działają bez aplikacji Apple *Skróty* i bez jej ikonki na pasku:
  - `⌘§` — cichy zrzut ekranu (`screencapture -x`) i sprawdzenie pytania,
  - `⌃§` — ukrycie / pokazanie widgetu na pasku menu.
- **Lokalne materiały z kursu (PDF, PPTX, DOC, DOCX, MD, TXT)** — opcjonalny folder z wykładami indeksowany przyrostowo do czystego Markdowna i bazy **SQLite FTS5** w `.cache/`.
  - Przed pytaniem lokalny **Apple Vision OCR** odczytuje treść ze zrzutu i wybiera najlepiej dopasowane strony/slajdy (priorytet przed `search_web`).
  - Dla stron PDF zawierających rysunki/diagramy renderowany jest także podgląd slajdu jako obrazek referencyjny dla modelu.
- **Kontekst tematyczny** — tryb `Auto (dowolny)` lub `Własny temat...` ustawiany bezpośrednio z menu.

---

## Wymagania
- **macOS** (wykorzystuje `screencapture`, `osascript`, `textutil`, Apple `Vision`, `Quartz`, `AppKit`)
- **Python 3.11+**
- Zalogowane **[Antigravity CLI (`agy`)](https://antigravity.google/)** (`agy login`)

---

## Instalacja

```zsh
git clone https://github.com/WhyCoreDumped/quiz-helper.git
cd quiz-helper

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
```

Nadaj prawa wykonywania skryptom (jeśli nie są zachowane):
```zsh
chmod +x *.sh
```

### Uprawnienia macOS (jednorazowo)
1. **Nagrywanie ekranu** (*Ustawienia systemowe → Prywatność i ochrona → Nagrywanie ekranu*) — dla aplikacji, z której uruchamiasz widget (np. Terminal / iTerm).
2. **Monitorowanie wejścia** (*Ustawienia systemowe → Prywatność i ochrona → Monitorowanie wejścia*) — dla **Python**, aby działały globalne skróty `⌘§` i `⌃§`.

---

## Użycie

### Start / Stop / Przełączenie widgetu
```zsh
./start_menubar.sh    # uruchamia widget w tle (odpięty od terminala)
./stop_menubar.sh     # zatrzymuje widget
./toggle_menubar.sh   # przełącza start/stop
```
Po uruchomieniu skrót **`⌃§`** ukrywa/pokazuje ikonę na pasku, a **`⌘§`** sprawdza aktualne pytanie na ekranie (możesz też kliknąć `Sprawdź teraz` w menu).

### Praca z własnymi materiałami
Folder z materiałami (`.pdf`, `.pptx`, `.doc`, `.docx`, `.md`, `.txt`) możesz wskazać z menu widgetu (**`Materiały` → `Wybierz folder...`**) lub ustawić `MATERIALS_DIR` w `.env`.

- **Przygotowanie z góry (przed pierwszym pytaniem):**
  - z menu widgetu kliknij **`Materiały` → `Przygotuj materiały`**, albo
  - w terminalu uruchom:
    ```zsh
    ./prepare_materials.sh /sciezka/do/materialow
    ```
  *(Opcjonalnie z flagą `--rebuild`, aby przebudować cache od zera. Starsze binarne `.ppt` warto wyeksportować jako `.pptx` lub `.pdf`.)*
- **Automatyczny fallback:** jeśli nie przygotujesz materiałów ręcznie, indeks zbuduje się automatycznie przy pierwszym pytaniu (a kolejne uruchomienia aktualizują tylko zmienione pliki).

### Sprawdzenie modeli i limitów subskrypcji
```zsh
uv run quiz-models
```

---

## Konfiguracja (`.env`)
Wszystkie opcje są opisane w [`.env.example`](.env.example):

| Zmienna | Domyślnie | Opis |
| --- | --- | --- |
| `AGY_MODEL` | `gemini-4-hydrogen-medium` | Model z subskrypcji `agy` (np. `gemini-4-hydrogen-high`, `gemini-4-hydrogen-low`) |
| `AGY_TIMEOUT` | `0` | Limit czasu w sekundach (`0` = bez limitu) |
| `AGY_BIN` | auto (`PATH` / `~/.local/bin/agy`) | Ścieżka do pliku wykonywalnego `agy` |
| `HOTKEY_CHECK` | `cmd+§` | Globalny skrót sprawdzania pytania |
| `HOTKEY_TOGGLE` | `ctrl+§` | Globalny skrót pokazywania/ukrywania widgetu |
| `QUIZ_TOPIC` | *(puste)* | Domyślny kontekst tematyczny (nadpisywany z menu) |
| `MATERIALS_DIR` | *(puste)* | Domyślny folder z materiałami (nadpisywany z menu) |
| `SCREEN_REGION` | *(puste)* | Opcjonalny wycinek ekranu `x,y,szerokosc,wysokosc` |

---

## Struktura projektu
- [`src/quiz_helper/config.py`](src/quiz_helper/config.py) — wspólne ścieżki projektu (`.env`, `.cache/`)
- [`src/quiz_helper/pipeline/markdown.py`](src/quiz_helper/pipeline/markdown.py) — zunifikowana konwersja do Markdown, usuwanie boilerplate'u/szumu i chunking świadomy składni, tabel i spójności leksykalnej
- [`src/quiz_helper/pipeline/index.py`](src/quiz_helper/pipeline/index.py) — Apple Vision OCR / RapidOCR, indeks SQLite FTS5 i renderowanie stron PDF
- [`src/quiz_helper/cli/ask.py`](src/quiz_helper/cli/ask.py) — zrzut ekranu, wyszukiwanie w materiałach i wywołanie `agy -p` (`quiz-check`)
- [`src/quiz_helper/cli/prepare.py`](src/quiz_helper/cli/prepare.py) / [`prepare_materials.sh`](prepare_materials.sh) — osobne przygotowanie i konwersja materiałów z CLI (`quiz-prepare`)
- [`src/quiz_helper/cli/models.py`](src/quiz_helper/cli/models.py) — podgląd dostępnych modeli i użycia subskrypcji (`quiz-models`)
- [`src/quiz_helper/ui/menubar.py`](src/quiz_helper/ui/menubar.py) — aplikacja paska menu (`rumps`) i obsługa globalnych skrótów (`Quartz CGEventTap`, `quiz-menubar`)
- [`docs/architecture-decisions.md`](docs/architecture-decisions.md) — decyzje architektoniczne (ADR) poparte testami na rzeczywistych danych
- [`run_check.sh`](run_check.sh), [`start_menubar.sh`](start_menubar.sh), [`stop_menubar.sh`](stop_menubar.sh), [`toggle_menubar.sh`](toggle_menubar.sh) — skrypty pomocnicze

# FluxSort

Organize messy folders without giving up control of your files.

FluxSort is a desktop app that turns a cluttered folder into a tidy set of subfolders — Documents, Images, Videos, and so on. The part we care most about is that it never surprises you. Before it moves a single file, it shows you exactly what will go where and why. You review it, you approve it, and only then does anything happen.

Everything runs on your own computer. There's no account to create, no cloud to upload to, and no AI service in the middle. The sorting engine is plain Python, and the desktop app and the command-line tool share it.

## Why you might like it

- **You see the plan first.** Every proposed move shows its destination, the evidence behind the decision, and a plain-language explanation.
- **Nothing moves without you.** Preview, review, then apply. There's no hidden overwrite mode at all.
- **Uncertain files stay put.** When FluxSort isn't confident about a file, it lands in a review queue instead of being guessed into a folder.
- **Mistakes are reversible.** Every batch is recorded, and undo verifies each file's fingerprint before putting it back, so it never clobbers something new.
- **Private by design.** File names and contents never leave your machine.
- **Runs on Windows, macOS, and Linux.**

## Screenshots

These are the real Flutter interface, running on Linux with throwaway demo files. Window borders and the folder picker look different per platform, but the workflow is the same.

### Preview before anything moves

Each ribbon is a file, pouring from the folder as it is now into the folders it would be sorted into. Click a folder to see only its files, or drag a file onto one to send it there. Files that need a second look stay untouched when you move the rest.

![FluxSort with a Downloads folder open: colored ribbons show 20 files going into six folders, above a list of the files and a panel for the selected one](docs/screenshots/preview.png)

### Understand uncertain files

Select a file to see why it was sorted the way it was. Here a `.jpg` extension conflicts with a PDF signature, so the file waits for review instead of moving automatically.

![A file marked Unsure because its JPG extension conflicts with a PDF header, with buttons to choose a folder or leave it in place](docs/screenshots/review.png)

## How it works

1. **Pick a folder** with the native directory picker, or drag one in. Selecting a folder doesn't move anything.
2. **Scan and preview.** FluxSort classifies each file using its extension, a bounded read of its signature, and its metadata — then shows you the proposed destination and the reasoning for every file.
3. **Review the uncertain ones.** Pick a category for each, or leave them in place. Files with unknown or conflicting evidence never move on their own.
4. **Apply.** Confirm once, and the engine re-checks every source file against its snapshot before moving it. Conflicts resolve by renaming or skipping, never overwriting.
5. **Undo if you need to.** Browse past batches, preview an undo, then confirm it. Files that changed since, or whose original spot is now taken, are flagged for you to handle rather than silently replaced.

## Running it

The desktop app isn't published yet, so for now you run it from source. It needs Python and Flutter, plus the usual desktop build tools for your platform.

### Prerequisites

- Python 3.10+ (CI uses 3.11).
- Stable Flutter 3.41.x.
- Your platform's Flutter toolchain: Linux needs GTK3 development headers, clang, CMake, Ninja, and pkg-config; Windows needs Visual Studio with "Desktop development with C++"; macOS needs Xcode and its command-line tools.
- `flutter doctor -v` is the quick way to check your host. The build helper won't install system packages or run `sudo` for you.

### Get it running

```bash
git clone https://github.com/ItsPriyamSri/Flux-Sort.git
cd Flux-Sort
python -m venv .venv
# Linux / macOS
source .venv/bin/activate
# Windows PowerShell instead:
# .venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,packaging]"
```

Then start Flutter on your host:

```bash
cd desktop
flutter pub get
flutter run -d linux
# Windows: flutter run -d windows
# macOS:   flutter run -d macos
```

Flutter starts and owns the Python engine for you. It finds `.venv/bin/python` (`.venv\Scripts\python.exe` on Windows) and runs `python -m src.desktop_server`. If discovery fails, set `FLUXSORT_ROOT` to the absolute checkout path, or `FLUXSORT_PYTHON` to a specific Python executable. Packaged builds bundle their own Python, so everyday users won't need to install it.

The engine listens on `127.0.0.1` with a random per-launch token, which keeps other local programs and websites from talking to it. It's a convenience layer, not a sandbox — file contents stay local, but don't reuse the token as a permanent credential or bind the engine publicly.

## Building installers

From the repository root, using the Python environment with the `packaging` extra:

```bash
python scripts/build_desktop.py --help
python scripts/build_desktop.py
# Target a specific host explicitly:
python scripts/build_desktop.py --platform linux
# Build and test just the bundled Python engine, no Flutter or GUI libs:
python scripts/build_desktop.py --engine-only
```

The script freezes the Python engine with PyInstaller, smoke-tests it, builds the native Flutter release, and bundles everything into a portable archive (a `.zip` on Windows, `.tar.gz` elsewhere). Extract the whole bundle and launch `fluxsort`, `fluxsort.exe`, or `fluxsort.app` — keep the files together, since the app depends on its bundled engine.

These are unsigned development builds, so Windows SmartScreen or macOS Gatekeeper may warn about them. Signing and notarization come later, once the app is validated on real machines.

## Safety

FluxSort is built around the idea that moving files is a big deal, so it errs on the side of caution:

- Preview and approval are separate steps from execution. Every source file is re-checked against its snapshot right before it moves.
- It never overwrites an occupied path, and it doesn't follow symlinks, junctions, or special files as input.
- Undo is conditional: it refuses rather than risk replacing a file that changed or whose original path is now taken.
- Batch history lives in the folder itself (`.fluxsort_operations.json`), so it travels with your files.

That said, no local tool can protect you from a failing disk, another program moving files mid-run, or a filesystem that doesn't support safe rename operations. Work from a backup and try it on a disposable folder first.

## The command line

`fluxsort` is a full-screen terminal app with the same preview, review, apply, and undo as the desktop app. It needs only Python.

![FluxSort in a terminal: files grouped by destination folder under a colored strip showing how much goes where](docs/screenshots/cli.png)

```bash
fluxsort                  # choose a folder, then see the plan
fluxsort ~/Downloads      # go straight to the plan
```

The strip along the top shows how the files divide between folders, and fills up as they move. The keys you can use are listed along the bottom; press `?` for all of them. The mouse works too.

| Key | What it does |
| --- | --- |
| `1`–`4` | Organize, Review, History, Settings |
| `space` | Move this file, or leave it where it is |
| `c` | Send it to a different folder |
| `a` | Apply the plan, after a confirmation |
| `u` | Undo the last batch |
| `/` | Filter the list |
| `t` | Change the color theme |

For scripts, each step is also a plain command:

```bash
fluxsort scan ~/Downloads           # print the plan, move nothing
fluxsort scan ~/Downloads --json
fluxsort sort ~/Downloads           # print the plan, ask, then move
fluxsort sort ~/Downloads --yes     # no question, for scheduled jobs
fluxsort history ~/Downloads
fluxsort undo ~/Downloads
```

- Files that need review always stay where they are, even with `--yes`.
- Settings are shared with the desktop app. `--preset detailed` uses the finer set of folders for one run.
- If your font draws boxes instead of lines, add `--ascii`. `NO_COLOR` is respected, and `--plain` gives a numbered menu without the full-screen interface.

Installing the package also adds two other commands:

- `fluxsort-serve` — the legacy web interface (needs Node.js 18+ and a frontend build).
- `fluxsort-engine` — the local engine transport the Flutter app uses.

The optional legacy Gemini features are still available to old callers but are not used or required by the desktop app.

## Repository layout

- `desktop/` — the Flutter app and its platform runners.
- `src/` — Python classification, planning, safe file operations, config, and APIs.
- `scripts/build_desktop.py` — native packaging and frozen-engine validation.
- `scripts/engine_entry.py` — the PyInstaller bootstrap.
- `tests/` — Python regression and integration tests.
- `frontend/` — the legacy React web interface.
- `src/cli.py`, `src/tui.py`, `src/terminal.py` — the command line, its full-screen interface, and what they share.
- `flux_sort.py`, `fluxsort_serve.py` — entry points, shipped in the wheel.
- `docs/design/flutter-desktop-organizer.md` — the original design and scope.

Run the Python tests from an activated environment:

```bash
python -m pytest tests -v
cd desktop
flutter analyze
flutter test
```

## License

MIT.

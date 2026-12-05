# FluxSort

**Organize messy folders without giving up control of your files.**

FluxSort is a local-first desktop file organizer built with Flutter and Python. Choose a folder, see exactly what will move and why, review uncertain files, then approve the changes. No account, cloud service, or AI API is needed. File processing stays on your computer; the desktop interface talks to its Python engine over authenticated loopback HTTP.

- **Preview before applying:** exact destinations, classification evidence, and conflict explanations.
- **Keep uncertain files untouched:** review them individually or apply only the ready subset.
- **Make it yours:** Simple and Detailed presets, ordered custom rules, and custom destination folders.
- **Recover carefully:** durable batch history and fingerprint-checked undo without overwriting occupied paths.
- **Stay focused:** native folder selection, drag-and-drop, light/dark themes, and no watchers, schedules, or cloud sync.

## Screenshots

Actual Flutter interface captured in the browser developer preview using disposable demo files. Native window chrome and folder selection differ by platform; these screenshots do not imply native release validation.

### Preview before anything moves

Review exact destinations and the number of files ready to move. Files needing review remain untouched when you apply the ready subset.

![FluxSort dark-theme preview showing proposed destinations, three files ready to move, and two files needing review](docs/screenshots/preview.png)

### Understand uncertain files

Expand a file to inspect its classification evidence. Here, a `.jpg` extension conflicts with a PDF signature, so the file requires review rather than moving automatically.

![FluxSort expanded review showing a JPG extension conflicting with a PDF signature, its confidence, and classification evidence](docs/screenshots/review.png)

## Platforms and availability

FluxSort targets **Windows, macOS, and Linux**. Native runners, host-specific packaging, and a three-platform CI workflow are included. Full native release validation is still pending; this is not yet a signed, production-validated release.

| Platform | Packaged form | Current caveat |
| --- | --- | --- |
| Windows | Portable ZIP with `fluxsort.exe` and bundled engine | Native validation and distribution signing pending |
| macOS | App bundle in a TAR.GZ archive | Native validation and Developer ID signing/notarization pending |
| Linux | Portable TAR.GZ with `fluxsort` and bundled engine | Requires compatible system libraries; local GUI build blocked by missing GTK3 development headers |

The browser build is a **developer preview only**, not a hosted file-organizing service. The existing `fluxsort` Python CLI remains supported; `fluxsort-serve` is the separate legacy React interface.

## How do I use it?

**Today:** clone this repository and follow [Develop and run](#develop-and-run). Python, Flutter, and your platform's desktop build tools are required for this source workflow.

**For everyday users:** the intended delivery is a downloadable desktop bundle from [GitHub Releases](https://github.com/ItsPriyamSri/Flux-Sort/releases). No releases are published yet. Packaging already bundles Python, so those downloads will not require users to install Python or Flutter. Extract the whole bundle and launch the app; do not separate the executable from its accompanying files.

The current CI uploads development archives to workflow runs, not GitHub Releases. Automatic version-tag publishing, installers, signing, and notarization are not yet configured. No backend hosting is needed to run the desktop app.

## Desktop workflow

1. **Choose a folder** using the native directory picker or drop a folder into Organize. Selecting a folder does not move anything. Hidden-file and recursive scanning are explicit settings.
2. **Scan and preview** using the Simple or Detailed preset. Classification combines local extensions, bounded signature reads, metadata, and ordered custom rules. Inspect each file's evidence and explanation, proposed destination, and conflict status.
3. **Review uncertain files.** Choose a category or leave them in place. Unknown or conflicting evidence is not permission to move a file. Rules can match extensions, filename patterns, or signatures.
4. **Apply only after confirmation.** The engine checks the approved plan revision and source snapshots again, resolves conflicts by rename or skip, and reports per-file failures. There is no destructive overwrite option in the desktop flow.
5. **History and undo.** Inspect whole batches, preview an undo, and confirm it. Files that changed or whose original paths are occupied require manual attention; partial undo is reported rather than silently overwriting data.

## Develop and run

### Prerequisites

- Python 3.10+; CI uses Python 3.11.
- Stable Flutter **3.41.x** (with its bundled Dart SDK).
- Native Flutter toolchain for your host: Linux GTK3 development headers, clang, CMake, Ninja and pkg-config; Windows Visual Studio with Desktop development with C++; or macOS Xcode and its command-line tools (CocoaPods if requested by Flutter).
- Run `flutter doctor -v` to check your host. The build helper does not install system packages or run `sudo`.

Clone the repository and create the Python environment:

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

Then start Flutter on the **current host**:

```bash
cd desktop
flutter pub get
flutter run -d linux
# On Windows use: flutter run -d windows
# On macOS use:   flutter run -d macos
```

Flutter starts and owns the engine automatically. In a checkout it finds `.venv/bin/python` (`.venv\Scripts\python.exe` on Windows), then runs `python -m src.desktop_server`. Set `FLUXSORT_ROOT` to an absolute checkout path if discovery is unavailable, or `FLUXSORT_PYTHON` to an absolute Python executable to override the environment. Packaged apps use the bundled engine first and need no separately installed Python.

### Local engine protocol

`fluxsort-engine` is the installed transport entry point, not a second application that users normally launch manually. The parent supplies a random per-launch `FLUXSORT_TOKEN` of at least 32 characters, keeps the engine's stdin pipe open, and reads the first JSON stdout line, `{"port": ..., "version": "3.0.0"}`. The engine binds to `127.0.0.1` on an ephemeral port, requires `Authorization: Bearer <token>` on `/api/desktop` requests, and exits when the parent closes stdin. Do not publish the token, bind the engine publicly, or reuse it as a permanent service credential. `FLUXSORT_CONFIG_DIR` can isolate configuration for development/testing.

## Build portable desktop artifacts

Run from the repository root, using the Python environment with the `packaging` extra:

```bash
python scripts/build_desktop.py --help
python scripts/build_desktop.py
# Optional explicit native host:
python scripts/build_desktop.py --platform linux
# Build and test the bundled Python engine without Flutter/native GUI libraries:
python scripts/build_desktop.py --engine-only
# All relative output/work paths are resolved against the repository root:
python scripts/build_desktop.py --output-dir dist/custom --work-dir build/custom
```

`--platform` accepts `linux`, `windows`, or `macos`, but must match the current host: neither Flutter nor PyInstaller cross-compilation is attempted. `--flutter PATH` selects a Flutter installation. Paths containing spaces are supported; subprocess arguments are passed separately, not composed into shell commands.

The helper:

- Freezes `scripts/engine_entry.py`, which imports `src.desktop_server` as a package, with PyInstaller `--onedir --name fluxsort-engine`. Python and imported runtime dependencies are bundled; desktop imports do not require the legacy Gemini integration.
- Smoke-tests the frozen engine outside the checkout: startup/version, rejected unauthenticated access, authenticated health, a disposable-folder scan/preview/apply/undo roundtrip, and shutdown on stdin EOF.
- Builds the native Flutter release, copies its complete bundle, and embeds the **entire** PyInstaller output, including `_internal` and runtime libraries. It repeats the engine smoke test at the final location.
- Creates a fresh, uniquely named directory beneath `dist/desktop/` (or `--output-dir`) and a matching `.zip` on Windows or `.tar.gz` on Linux/macOS. POSIX archives preserve executable bits and macOS framework symlinks. It never broadly deletes or replaces an existing output directory; only its own temporary work directory is cleaned up.

Expected extracted layouts:

```text
Linux                         Windows
fluxsort                      fluxsort.exe
sidecar/fluxsort-engine        sidecar/fluxsort-engine.exe
sidecar/_internal/            sidecar/_internal/
[Flutter libraries/data]      [Flutter libraries/data]

macOS
fluxsort.app/Contents/MacOS/fluxsort
fluxsort.app/Contents/Resources/sidecar/fluxsort-engine
fluxsort.app/Contents/Resources/sidecar/_internal/
```

Extract and keep the whole bundle together, then launch `fluxsort`, `fluxsort.exe`, or `fluxsort.app`. Engine-only artifacts contain `sidecar/` and are for development/testing, not a standalone graphical app. Linux still needs compatible host GUI/system libraries; bundled Python does not make an artifact portable across arbitrary Linux distributions or CPU architectures. Build on the oldest supported target environment and validate on real machines.

### Signing and release limitations

macOS builds target direct distribution, not the Mac App Store, and do not enable App Sandbox. The Python sidecar must open and pin directory ancestors while accessing user-selected roots, which the generated Flutter sandbox cannot support as configured. Normal macOS filesystem permissions and privacy prompts still apply. An App Store version would require a separate security-scoped-access design; do not simply enable sandbox entitlements and assume the sidecar works.

These are **unsigned development artifacts**, not installers or production-trusted releases. Windows SmartScreen and macOS Gatekeeper may warn or block them. Embedding a sidecar changes the macOS app signature, so the helper applies an **ad-hoc** signature to the completed app for local testing, including nested code. This uses no identity or credentials and is not Developer ID signing or notarization. Production distribution requires a separately approved signing/notarization process covering the Python binary, libraries, frameworks, and final app; ad-hoc deep signing is not a substitute. No workflow publishes releases or uploads signing credentials.

## Tests and CI

From an activated environment at the repository root:

```bash
python -m pytest tests -v
cd desktop
flutter pub get
flutter analyze
flutter test
```

On Linux/macOS without activation, use `.venv/bin/python -m pytest tests -v`. The packaging helper always uses its own `sys.executable` for PyInstaller, so CI and Windows do not depend on a Unix virtualenv path.

`.github/workflows/desktop.yml` runs Python tests, Flutter analysis/widget tests, native release builds, and frozen-engine smoke tests on Ubuntu, Windows, and macOS with Python 3.11 and stable Flutter 3.41.x. It uploads portable archives as short-lived workflow artifacts only. GUI launch, native picker/drop, real-folder scan/review/apply/undo, offline operation, accessibility, and clean-machine compatibility still require manual validation on each supported OS; engine health checks alone do not establish those properties.

## Safety boundaries and limitations

- Preview and approval are separate from execution. Source snapshots and root containment are revalidated; duplicate requests and stale plans must not grant fresh permission to move files.
- Desktop apply/undo do **not overwrite** occupied paths. Symlinks, junctions/reparse points, and special files are not followed as ordinary input files. Safe filesystem operations use no-follow/descriptor-based primitives where available and fail closed rather than use an unsafe fallback.
- Linux/macOS use no-follow directory descriptors and exclusive hard-link/unlink operations; Windows uses pinned Win32 handles, exclusive native rename, and OS byte-range locks. Cross-volume moves have no copy/delete fallback. Windows has no equivalent unprivileged directory fsync, and filesystems without stable file IDs may leave recovery conflicts. Windows/macOS native behavior still needs validation on those hosts before release; do not treat successful packaging as proof of filesystem safety.
- Batch history is local to the selected root in `.fluxsort_operations.json`, with `.fluxsort.lock` for cooperating processes; existing `.fluxsort_history.json` is retained for compatibility. Keep these files with the folder. Atomic journals and recovery records reduce crash ambiguity, but are not backups.
- Undo is conditional, not a guarantee against later edits, external renames, disk failures, unsupported filesystems, or hostile concurrent writers. Advisory locking cannot control other applications. Work from backups and test with disposable folders first; cross-device or unsupported safe operations may be refused.
- A loopback address plus per-launch authentication limits access from websites and other local callers; it is not an OS sandbox or protection from a compromised user account. File contents and names stay local in the desktop workflow. Do not apply these desktop guarantees to legacy AI/web features without reviewing their separate behavior.

## Compatibility interfaces

Installing the Python package preserves all three commands:

- `fluxsort`: existing interactive CLI.
- `fluxsort-serve`: existing web server/browser interface.
- `fluxsort-engine`: Flutter-owned local engine transport.

To use the legacy web interface from a checkout (Node.js 18+ required):

```bash
cd frontend
npm ci
npm run build
cd ..
fluxsort-serve
```

The frontend assets are built separately; a Python wheel alone does not bundle the React UI. Existing optional Gemini functionality remains available to legacy callers and may send data to its configured provider if enabled. It is not used or needed by the new desktop engine. Existing Python dependency constraints are retained for compatibility.

## Repository layout

- `desktop/`: Flutter application and platform runners.
- `src/`: Python classification, planning, safe operations, configuration, and APIs.
- `scripts/build_desktop.py`: native packaging and frozen-engine validation.
- `scripts/engine_entry.py`: package-aware PyInstaller bootstrap.
- `tests/`: Python regression/integration tests.
- `frontend/`: legacy React web interface.
- `flux_sort.py`, `fluxsort_serve.py`: compatibility entry points, included in the wheel.
- `docs/design/flutter-desktop-organizer.md`: original design and scope reference.

## License

MIT.

# FluxSort desktop

Flutter frontend for the shared local Python engine. See the [repository README](../README.md) for Python setup, native prerequisites, safety boundaries, packaging, and platform validation requirements.

## Run

From this directory, with the repository's Python environment prepared:

```sh
flutter pub get
flutter run -d linux
# On the corresponding host: flutter run -d windows / flutter run -d macos
```

The app launches an authenticated loopback sidecar automatically. Development discovers the checkout and its `.venv`; `FLUXSORT_ROOT` and `FLUXSORT_PYTHON` override discovery. Release bundles include the complete frozen engine.

## Test

```sh
flutter analyze
flutter test
```

The real-engine integration test is opt-in. Set `FLUXSORT_CONFIG_DIR` to an absolute path beneath this directory's `build/` directory, then run:

```sh
flutter test test/engine_integration_test.dart --dart-define=FLUXSORT_ENGINE_TEST=true
```

It creates disposable files and tests scan, revision, apply, history, undo, and sidecar shutdown. No personal folder is used.

## Developer browser preview

Web is only a debug verification surface, not a deployed organizer. Start the Python engine with an isolated configuration directory, a temporary token, and an explicit loopback preview origin. Pass the same engine URL and token with `FLUXSORT_API_URL` and `FLUXSORT_API_TOKEN` Dart defines when running `flutter run -d web-server`. Never publish a token-bearing debug build.

The browser uses a developer-only path dialog. Native picker/drop, application lifecycle, filesystem permissions, and accessibility still need testing in each desktop runner.

## Modules

- `lib/core/`: authenticated transport, sidecar ownership, workflow state.
- `lib/core/local*.dart`: image previews and the usual folders, which the browser preview does without.
- `lib/features/`: Organize and its file inspector, History, Rules, Settings, the sidebar, shared page layout and dialogs.
- `lib/ui/`: colors, type, text formatting, and the flow drawing. The font is Mona Sans, under the license in `assets/fonts/OFL.txt`.
- `lib/main.dart`: window layout, startup and exit handling.
- `test/`: transport, widget, state, and real-engine integration tests.

macOS targets direct distribution without App Sandbox; see the repository README before packaging or changing entitlements.

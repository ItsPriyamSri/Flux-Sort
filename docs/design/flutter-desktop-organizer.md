# FluxSort Flutter Desktop Organizer

Status: implementation approved in conversation and built. This document retains the original design; the implementation isolates desktop endpoints under `/api/desktop` and uses cancellable polled jobs instead of extending the legacy WebSocket API. Local automated validation is complete; native picker/drop, accessibility, clean-machine, and release acceptance gates still require testing on each target OS.

## Objective

Turn FluxSort into a polished Windows, macOS, and Linux desktop application that organizes any user-selected folder through scan, explainable preview, review, and explicit approval. Preserve the existing `fluxsort` CLI and reuse its Python engine, while making local deterministic classification, safe moves, and reliable undo the default experience.

## Existing foundation and constraints

Reuse rather than rewrite:

- CLI entry point: `flux_sort.py:458` and the `fluxsort` script in `pyproject.toml:26`.
- Extension detection and file metadata: `src/file_detector.py:247`.
- Directory traversal and progress callbacks: `src/file_scanner.py:59`.
- Moves, conflicts, history, and undo: `src/file_sorter.py:64`.
- Configuration and taxonomy: `src/config.py:24`.
- FastAPI transport and existing scan/progress/taxonomy/settings routes: `src/api/server.py:34`.

Correct these integration blockers before building the desktop workflow on top of them:

- API execution can move files and then fail to serialize history because it stores a string where the core expects `FileCategory` (`src/api/routes/sort.py:107`, `src/file_sorter.py:30`).
- API execution bypasses core conflict behavior and accepts unchecked client paths (`src/api/routes/sort.py:91`).
- Dry-run destinations do not include conflict outcomes (`src/file_sorter.py:208`).
- History records unsuccessful moves, truncates individual records rather than batches, writes non-atomically, and permits unsafe/repeated undo (`src/file_sorter.py:132`, `src/file_sorter.py:276`, `src/file_sorter.py:329`).
- Existing tests cover only extension detection (`tests/test_file_detector.py:14`).

The repository has no Flutter project yet. Flutter 3.41.0 and Dart 3.11.0 are available in the development environment.

## Architecture

Use a **Flutter desktop frontend plus a bundled local Python sidecar**:

```text
Flutter desktop application (desktop/)
  Native directory picker + folder drag/drop
  Organize / History / Rules / Settings
                  |
        Loopback HTTP + WebSocket
        Ephemeral port + per-launch token
                  |
FastAPI sidecar (existing src/api/)
                  |
Scan -> local classification -> organization plan -> approved execution
                  |
Python detector / scanner / planner / sorter / config
                  |
             Local filesystem
```

- Development runs the sidecar from the current Python environment. Release builds bundle a frozen Python runtime and the FastAPI application with each Flutter platform build, so everyday users do not install Python.
- Start Uvicorn on `127.0.0.1` with an ephemeral port, no browser opening, a random per-launch token, and lifecycle ownership by Flutter. Reuse the existing health and progress protocols.
- Keep transport code out of the core engine. The CLI continues to call the same scanner, detector, and sorter directly; its entry point and interactive workflow remain supported.
- Do not require Gemini or any network service. The desktop classifier is deterministic and local. Existing optional AI code can remain for compatibility, but it is neither required nor enabled by the desktop workflow.
- Use feature-first Flutter modules for `organize`, `history`, `rules`, and `settings`, with shared sidecar/API infrastructure. Use Riverpod for explicit async state, `file_picker` for native selection, `desktop_drop` for folder drops, and virtualized lists/tables for large plans.

## Local classification and presets

Evolve the existing detector instead of creating a parallel AI-dependent classifier:

1. Apply explicit user rules first.
2. Read bounded magic-byte signatures for recognized formats and use available filesystem/format metadata locally.
3. Combine signature, extension, and metadata evidence. Agreement produces high confidence; conflict or missing evidence lowers confidence.
4. Return stable reason codes and human-readable evidence with every decision.
5. Put unknown, mismatched, or low-confidence files in the review queue. Leave them in place unless the user chooses a category.

Ship two focused presets:

- **Simple (default):** Documents, Images, Videos, Audio, Archives, Code, and Other recognized files.
- **Detailed:** the existing finer-grained categories, including ebooks, fonts, data, web, and 3D models.

Custom rules extend the existing taxonomy/configuration model with ordered extension, filename-pattern, and signature conditions, destination category, priority, and enabled state. Avoid schedules, watch folders, cloud sync, and broad automation in this iteration.

## Data model

Keep JSON configuration and per-root history; no database is needed.

| Type | Essential fields and behavior |
| --- | --- |
| `FileEvidence` | Extension, detected signature/MIME, size, `mtime_ns`, and bounded metadata; contains no uploaded content. |
| `ClassificationDecision` | Category ID/name, confidence, reason codes, explanation, evidence, and whether review is required. |
| `PlannedMove` | Stable move ID, source, proposed destination, decision, source snapshot, action (`move`, `skip`, `review`), and conflict/resolution state. |
| `OrganizationPlan` | Plan ID/revision, scan ID, canonical root, preset, moves, review items, conflicts, summary, and creation time. Only approved moves can be applied. |
| `OperationBatch` | Batch ID, root, plan revision, timestamps, status, successful move records, failures, and undo status. Category is a string-safe value so custom taxonomy works. |
| `Preset` / `Rule` | Built-in/custom identity, ordered conditions, category mapping, and review threshold; stored through the existing config/taxonomy facilities. |

Version the history schema and retain whole batches, not the latest 1,000 individual records. Read existing history during migration. Journal batch start and each successful move using atomic temp-file replacement; never record a failed move as successful. Undo is batch-oriented and records partial/completed undo state.

## API contract

Reuse existing scan, progress, taxonomy, settings, health, and history paths where practical. All sidecar routes require the per-launch token; there is no remote access.

| Method/path | Contract |
| --- | --- |
| `POST /api/scan` | Retain `{directory, include_hidden}` and add explicit depth/pattern options only as needed. Canonicalize and validate the selected directory. |
| `GET /api/scan/{scan_id}` + `WS /ws/progress/{scan_id}` | Retain scan results/progress; add snapshot identity needed for stale-plan detection and support cancellation/expiry. |
| `POST /api/sort/plan` | `{scan_id, preset_id}` returns a complete `OrganizationPlan`, including final proposed destinations, explanations, conflicts, and review items. |
| `PATCH /api/sort/plan/{plan_id}` | Apply category/skip/conflict decisions by move ID and return a new revision. Clients never submit arbitrary destination paths. |
| `POST /api/sort/execute` | `{plan_id, revision, idempotency_key}`. Revalidate the plan, source snapshots, root containment, and conflicts; execute only approved moves and return batch/per-file results. Replaying a completed key returns the original result. |
| `GET /api/history?directory=...` | Return batch summaries with expandable file records and undo state. |
| `POST /api/history/undo/{operation_id}` | Support a dry-run preflight followed by confirmed execution with an idempotency key. Never overwrite a file that now occupies an original source path. |
| Existing taxonomy/settings routes | Reuse for presets, rules, folder names, hidden files, and conflict preferences; validate folder names as safe single relative path components. |

Apply and undo run off the async event loop, report progress, and are safe against double-clicks, retries, stale plans, and application restart.

## Safety and threat model

The sidecar is reachable only by local processes, but hostile websites or another local process could attempt to call it. Require an unguessable per-launch authorization token, disable unused cross-origin access, bind only to loopback, and shut down with the owning Flutter process.

Treat dropped paths, API input, filenames, taxonomy folder names, symlinks, and existing history as untrusted:

- Accept only existing directories selected by the user; do not follow directory symlinks by default and skip special files.
- Constrain every source and destination to the canonical selected root. The server derives destinations from approved plan records rather than trusting client paths.
- Verify source size/mtime immediately before each move; mark changed/missing sources instead of moving unexpected content.
- Default to rename or skip. Do not expose destructive overwrite in the desktop apply flow; preserving existing CLI behavior does not require carrying that risk into the GUI.
- Undo only when the moved file still matches the recorded operation and its original location is vacant. Surface conflicts for manual resolution.
- Never execute files, extract archives, fetch URLs, or send file names/content/metadata to external services in the local workflow.

## Desktop experience

Use a calm, flat, content-first Material 3 design with semantic light/dark themes, platform system typography, one consistent vector icon family, blue primary actions, amber review states, and red reserved for errors. Keep motion subtle and honor reduced-motion settings.

- **Organize:** prominent native-picker button and drop target; selected-root summary; cancellable scan progress; proposed folder summary; preview table with source → destination, category, confidence, conflict, and a plain-language “Why?” disclosure.
- **Review:** dedicated queue for uncertain files with evidence, category selection, and “Leave in place.” Users may apply the confident subset without being forced to categorize everything.
- **Apply:** final summary of move/skip/review/conflict counts and a confirmation step. Disable duplicate submission and show per-file failures with recovery guidance.
- **History:** batch-level operations, results, undo preflight, and clear partial-undo states.
- **Rules/Settings:** presets, ordered custom rules, category folder names, hidden-file behavior, and conflict preference only.

Support keyboard-only completion, visible focus, screen-reader semantics, text scaling, non-color status cues, and a button alternative to every drag action. Use an adaptive navigation rail/two-pane layout on wide windows and a single-pane flow on narrow windows.

## Non-functional requirements

- Handle typical consumer folders and at least 50,000-file scans without blocking Flutter rendering or the FastAPI event loop; virtualize large result lists and paginate if profiling requires it.
- Bound signature/metadata reads and avoid full-file hashing during normal scans.
- Provide responsive progress, cancellation, sidecar startup/error recovery, and useful offline behavior. No feature requires internet access.
- Make history writes atomic and execution resumable/recoverable enough that a crash never produces an ambiguous record of which moves completed.
- Add structured local diagnostics without logging authorization tokens or file contents.

## Implementation plan

1. **Baseline and safety kernel**
   - Add regression tests for current detector/scanner/sorter and CLI behavior.
   - Fix category serialization, dry-run conflicts, successful-only history, custom-category history, atomic versioned batches, and undo state/conflicts in `src/file_sorter.py`.
   - Route API execution through the shared safe engine rather than its separate `shutil.move` implementation.
   - Gate: Python unit/integration tests prove preview/apply/history/undo behavior on temporary directory trees.

2. **Deterministic planner and review model**
   - Extend detection with bounded signatures, evidence, confidence, and explanations.
   - Add the organization planner, Simple/Detailed presets, custom-rule evaluation, conflict-aware destinations, and stale-source snapshots.
   - Keep unknown/review files unmoved by default.
   - Gate: classification is explainable and deterministic; unsafe paths, symlink cases, conflicts, and stale plans are tested.

3. **Desktop sidecar contract**
   - Implement plan/revision/approved-execute APIs, idempotency, progress/cancellation, batch history, and undo preflight.
   - Add no-browser ephemeral-port/token startup and Flutter-owned shutdown while retaining `fluxsort-serve` for the existing web UI.
   - Gate: API contract tests and restart/double-submit/crash-recovery tests pass; existing CLI smoke tests remain green.

4. **Flutter application**
   - Scaffold `desktop/` for Windows, macOS, and Linux; add theme, adaptive navigation, typed API models, sidecar process management, and Riverpod state.
   - Implement native selection/drag-drop, scan, preview explanations, review overrides, apply confirmation, history/undo, rules, and settings.
   - Gate: Dart unit/widget tests plus end-to-end tests against a real temporary-directory sidecar; manually verify picker and drag/drop on each desktop OS.

5. **Packaging and release validation**
   - Freeze the Python sidecar and bundle it with Flutter artifacts for all three platforms; ensure source-tree paths are not required at runtime.
   - Add a Windows/macOS/Linux build-and-test matrix and packaged-app smoke tests.
   - Document desktop development/builds and retain CLI instructions. Treat the React UI as legacy during migration rather than maintaining two new desktop experiences.
   - Gate: clean-machine install/launch, scan/preview/apply/undo, offline operation, upgrade/history migration, and accessibility checks pass on all targets.

## Boundaries

**Always**

- Preserve `fluxsort` and reuse working Python components.
- Keep processing local, explain every classification, and require approval before moves.
- Make conflicts, partial failures, history, and undo visible and testable.
- Prefer a small set of understandable controls over feature accumulation.

**Ask first**

- Release signing/notarization, installer identities, and distribution credentials.
- Any future destructive overwrite/backup mode, background watching, or cloud/AI opt-in.
- Retiring the React UI or changing published CLI behavior.

**Never**

- No silent moves, automatic categorization of uncertain files, arbitrary client-supplied destinations, or unrecoverable overwrite in the desktop flow.
- No required account, cloud service, AI API, telemetry, scheduler, or folder watcher in this iteration.
- No rewrite of the Python engine in Dart or replacement of the CLI.

## Open questions / recommended defaults

1. **Runtime distribution:** bundle Python per platform (recommended for everyday users), with source-environment sidecar startup retained for development.
2. **Desktop overwrite:** omit it initially and support rename/skip only (recommended); add overwrite only with a separately designed backup/recovery model.
3. **Legacy web UI:** leave it functional during migration, but designate Flutter as the primary desktop product and avoid new feature work in React.
4. **Release packaging:** use unsigned development artifacts first; choose installer formats and signing after the workflow is validated on all three operating systems.

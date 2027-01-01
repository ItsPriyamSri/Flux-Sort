"""What the full-screen and plain-text command-line interfaces share.

Nothing here draws a screen: this is the folder session, the saved
preferences, the palettes and glyphs, and the text formatting.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from rich.cells import cell_len
from rich.style import Style
from rich.text import Text

from .config import ConfigManager
from .file_scanner import FileScanner
from .file_sorter import FileSorter
from .operation_store import OperationStore
from .planner import build_plan, canonical_root, revise_plan, verify_unchanged


# ── Look ─────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Palette:
    """Chrome stays neutral with one accent, so hue always means a category."""

    name: str
    label: str
    dark: bool
    bg: str
    raised: str
    line: str
    faint: str
    muted: str
    text: str
    accent: str
    good: str
    warn: str
    bad: str
    categories: tuple[str, ...]  # document, image, video, audio, archive, code

    def category(self, name: str) -> str:
        slot = _SLOTS.get(name)
        if slot is not None:
            return self.categories[slot]
        return self.muted if name in _PLAIN else self.accent


_SLOTS = {
    'Documents': 0, 'Ebooks': 0, 'Images': 1, 'Fonts': 1, 'Videos': 2, '3D Models': 2,
    'Audio': 3, 'Archives': 4, 'Mobile': 4, 'Code': 5, 'Web': 5,
    'Data': 5,
}
_PLAIN = {'Other', 'Miscellaneous', 'System'}

PALETTES = OrderedDict((p.name, p) for p in (
    Palette('copper', 'Copper', True, '#1b1e22', '#2b3037', '#3f4650', '#7f8996', '#98a1ad', '#dde1e6',
            '#e59a62', '#8fc08a', '#e3bd62', '#e8786f',
            ('#78a9dc', '#dc8fb8', '#e0796d', '#dcc06a', '#a990d8', '#86bd84')),
    Palette('daylight', 'Daylight', False, '#f6f7f8', '#e1e5ea', '#bcc3cc', '#6a7380', '#5b6470', '#1f252c',
            '#a8501c', '#2f7d3b', '#8a6100', '#b93228',
            ('#2762a8', '#a83a78', '#b8402f', '#876500', '#6a4bb0', '#2f7a40')),
    Palette('nord', 'Nord', True, '#2e3440', '#434c5e', '#59616f', '#8e99ab', '#a3adbf', '#eceff4',
            '#88c0d0', '#a3be8c', '#ebcb8b', '#d98b93',
            ('#81a1c1', '#c79ac0', '#d98b93', '#ebcb8b', '#b9a3d6', '#a3be8c')),
    Palette('gruvbox', 'Gruvbox', True, '#282828', '#3c3836', '#57504b', '#948878', '#a89984', '#ebdbb2',
            '#fe8019', '#b8bb26', '#fabd2f', '#fb5e4b',
            ('#83a598', '#d3869b', '#fb5e4b', '#fabd2f', '#b39bc8', '#b8bb26')),
    Palette('tokyo-night', 'Tokyo Night', True, '#1a1b26', '#2b2e42', '#414868', '#7a83ad', '#9aa5ce', '#c8d3f5',
            '#7dcfff', '#9ece6a', '#e0af68', '#f7768e',
            ('#7aa2f7', '#f29ac8', '#f7768e', '#e0af68', '#bb9af7', '#9ece6a')),
))


@dataclass(frozen=True)
class Glyphs:
    """Limited to shapes that ship in the default Windows console fonts."""

    cursor: str = '►'
    open: str = '▼'
    closed: str = '►'
    on: str = '■'
    off: str = '□'
    arrow: str = '→'
    bar: str = '█'
    track: str = '░'
    rule: str = '─'
    dot: str = '·'
    more: str = '…'


UNICODE = Glyphs()
ASCII = Glyphs('>', 'v', '>', '#', '-', '->', '#', '.', '-', '-', '...')


def pick_glyphs(force_ascii: bool = False) -> Glyphs:
    encoding = (getattr(sys.stdout, 'encoding', None) or 'ascii').lower()
    if force_ascii or os.environ.get('FLUXSORT_ASCII') or 'utf' not in encoding:
        return ASCII
    return UNICODE


# ── Text ─────────────────────────────────────────────────────────────────────

# Control characters could drive the terminal and bidi overrides can disguise an
# extension, so neither may reach the screen from a file name.
_UNSAFE = re.compile('[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]')


def clean(value) -> str:
    text = str(value).encode('utf-8', 'replace').decode('utf-8')
    return _UNSAFE.sub('\ufffd', text)


def size(value: int) -> str:
    amount = float(value)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if amount < 1000:
            return f'{amount:.0f} {unit}' if unit == 'B' or amount >= 100 else f'{amount:.1f} {unit}'
        amount /= 1024
    return f'{amount:.1f} TB'


def count(number: int, noun: str) -> str:
    plural = noun + ('es' if noun.endswith('ch') else 's')
    return f'{number:,} {noun if number == 1 else plural}'


def short_path(path, width: int | None = None) -> str:
    """Use ~ for home and, when tight, keep the end: the folder name matters most."""
    path = Path(path)
    try:
        inside = path.relative_to(Path.home())
        text = '~' if not inside.parts else '~' + os.sep + str(inside)
    except (ValueError, RuntimeError):
        text = str(path)
    text = clean(text)
    if width and cell_len(text) > width:
        while text and cell_len(text) > width - 3:
            text = text[1:]
        text = '...' + text
    return text


def when(stamp: str) -> str:
    try:
        moment = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return 'Unknown date'
    if moment.tzinfo is not None:
        moment = moment.astimezone()
    days = (datetime.now().date() - moment.date()).days
    day = {0: 'Today', 1: 'Yesterday'}.get(days) or f'{moment.day} {moment:%b %Y}'
    return f'{day} {moment:%H:%M}'


def batch_state(batch: dict) -> tuple[str, str]:
    """A plain word for a batch, and the palette role that colours it."""
    if batch['undo_status'] == 'undone':
        return 'undone', 'muted'
    if batch['undo_status'] in ('partial', 'conflict'):
        return 'undo incomplete', 'warn'
    return {'completed': ('applied', 'good'), 'partial': ('partly applied', 'warn'),
            'cancelled': ('stopped early', 'warn'), 'legacy': ('older version', 'muted'),
            'failed': ('nothing moved', 'bad')}.get(batch['status'], ('needs attention', 'bad'))


def batch_undoable(batch: dict) -> bool:
    return batch['undo_status'] != 'undone' and any(
        m['status'] == 'completed' and m.get('undo_status') != 'undone' for m in batch['moves'])


def flow(parts: list[tuple[str, int]], width: int, palette: Palette, glyphs: Glyphs,
         fraction: float = 1.0) -> Text:
    """One line showing a folder's make-up; `fraction` fills it as files move."""
    text = Text(end='', no_wrap=True)
    parts = [part for part in parts if part[1] > 0]
    total = sum(amount for _, amount in parts)
    if not total or width <= 0:
        return Text(glyphs.rule * max(width, 0), style=palette.line, end='', no_wrap=True)
    # Every category stays visible, even one file among thousands.
    visible = parts[:width]
    spare = width - len(visible)
    cells = [1 + spare * amount // total for _, amount in visible]
    order = sorted(range(len(cells)), key=lambda i: -(spare * visible[i][1] % total))
    for index in range(width - sum(cells)):
        cells[order[index % len(order)]] += 1
    filled = round(width * max(0.0, min(fraction, 1.0)))
    for (name, _), length in zip(visible, cells):
        lit = min(length, filled)
        filled -= lit
        color = palette.category(name)
        text.append(glyphs.bar * lit, color)
        text.append(glyphs.track * (length - lit), Style(color=color, dim=True))
    return text


# ── Session ──────────────────────────────────────────────────────────────────

DEFAULTS = dict(preset='simple', include_hidden=False, recursive=False, conflicts='rename',
                rules=[], theme='system')
CHOICES = dict(preset=('simple', 'detailed'), conflicts=('rename', 'skip'),
               include_hidden=(False, True), recursive=(False, True))


class Session:
    """Runs the same scan, plan, apply and undo pipeline as the desktop app."""

    def __init__(self, config_dir=None, overrides: dict | None = None):
        self.overrides = {key: value for key, value in (overrides or {}).items() if value is not None}
        self.manager = None
        self.saved = dict(DEFAULTS)
        self.theme = 'copper'
        try:
            self.manager = ConfigManager(config_dir or os.environ.get('FLUXSORT_CONFIG_DIR'))
            self._read()
        except (OSError, TypeError, ValueError):
            self.manager = None  # A read-only home must not stop anyone sorting.

    def _read(self):
        self.manager._config = None  # The desktop app may have written since.
        stored = self.manager.get_config().desktop or {}
        self.saved = {**DEFAULTS, **stored}
        for key, allowed in CHOICES.items():
            if self.saved[key] not in allowed:
                self.saved[key] = DEFAULTS[key]
        try:
            theme = json.loads(self._theme_file.read_text('utf-8')).get('theme')
            if theme in PALETTES:
                self.theme = theme
        except (OSError, ValueError, AttributeError):
            pass

    @property
    def _theme_file(self) -> Path:
        # Kept apart from fluxsort.json, whose desktop section rejects unknown keys.
        return self.manager.config_dir / 'terminal.json'

    @property
    def options(self) -> dict:
        return {**self.saved, **self.overrides}

    def set_option(self, key: str, value) -> bool:
        """Change a setting for this run and save it for both apps."""
        self.overrides.pop(key, None)
        if self.manager is not None:
            self._read()
        self.saved[key] = value
        if self.manager is None:
            return False
        config = self.manager.get_config()
        config.desktop = dict(self.saved)
        return self.manager.save_config(config)

    def set_theme(self, name: str) -> bool:
        self.theme = name
        if self.manager is None:
            return False
        try:
            self._theme_file.write_text(json.dumps({'theme': name}), 'utf-8')
            return True
        except OSError:
            return False

    @staticmethod
    def resolve(directory) -> Path:
        return canonical_root(str(Path(directory).expanduser().absolute()))

    def scan(self, root: Path, progress=None, cancel: threading.Event | None = None) -> dict:
        options = self.options
        scanner = FileScanner()
        if progress:
            scanner.set_progress_callback(lambda current, total: progress(current, total, 'Reading folder'))
        found = scanner.scan_directory(root, include_hidden=options['include_hidden'],
                                       max_depth=None if options['recursive'] else 0,
                                       cancel_event=cancel)
        return build_plan(found, options['preset'], options['rules'], options['conflicts'],
                          (lambda current, total: progress(current, total, 'Checking files'))
                          if progress else None, cancel)

    @staticmethod
    def revise(plan: dict, changes: list[dict]) -> dict:
        return revise_plan(plan, plan['revision'], changes)

    @staticmethod
    def apply(plan: dict, progress=None, cancel: threading.Event | None = None) -> dict:
        moves = ready(plan)
        if not moves:
            raise ValueError('No files are ready to move.')
        verify_unchanged(moves, cancel)
        return FileSorter(Path(plan['root'])).execute_moves(
            moves, operation_id=plan['id'], progress_callback=progress, cancel_event=cancel)

    @staticmethod
    def history(root: Path) -> list[dict]:
        # Opening a journal takes a lock file; don't leave one in folders
        # FluxSort has never organized.
        if not any((root / name).exists() for name in (OperationStore.JOURNAL, OperationStore.LEGACY)):
            return []
        return FileSorter(root).list_batches()

    @staticmethod
    def preview_undo(root: Path, batch_id: str) -> dict:
        return FileSorter(root).preview_undo(batch_id)

    @staticmethod
    def undo(root: Path, batch_id: str) -> dict:
        return FileSorter(root).undo_batch(batch_id)


def ready(plan: dict) -> list[dict]:
    return [move for move in plan['moves'] if move['action'] == 'move']


def in_review(plan: dict) -> list[dict]:
    return [move for move in plan['moves'] if move['action'] == 'review']


def settled(move: dict) -> bool:
    """Already sits in its own category folder, so there is nothing to decide."""
    return move['source'] == move['destination']


def by_folder(moves: list[dict]) -> 'OrderedDict[str, list[dict]]':
    groups: dict[str, list[dict]] = {}
    for move in moves:
        groups.setdefault(move['category'], []).append(move)
    return OrderedDict(sorted(groups.items(), key=lambda item: (-len(item[1]), item[0].casefold())))


def weight(moves: list[dict]) -> int:
    return sum(move['snapshot']['size'] for move in moves)

"""FluxSort's full-screen terminal interface."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.geometry import Region, Size
from textual.message import Message
from textual.screen import ModalScreen
from textual.scroll_view import ScrollView
from textual.strip import Strip
from textual.theme import Theme
from textual.widget import Widget
from textual.widgets import Input, Static

from . import __version__
from .file_scanner import ScanCancelled
from .planner import USER_CHOICE, validate_folder
from .terminal import (PALETTES, Glyphs, Palette, Session, batch_state, batch_undoable, by_folder, clean,
                       count, flow, in_review, pick_glyphs, ready, settled, short_path, size, weight, when)

# "FLUXSORT" on a 3x5 pixel grid, drawn two pixels per cell with half blocks.
_FONT = {'F': '111100110100100', 'L': '100100100100111', 'U': '101101101101111', 'X': '101101010101101',
         'S': '111100111001111', 'O': '111101101101111', 'R': '111101110101101', 'T': '111010010010010'}


def wordmark(palette: Palette, glyphs: Glyphs) -> Text:
    text = Text(no_wrap=True)
    if glyphs.bar == '#':
        return text.append('FLUX', f'bold {palette.accent}').append('SORT', f'bold {palette.text}')
    for row in (0, 2, 4):
        for index, letter in enumerate('FLUXSORT'):
            pixels = _FONT[letter]
            for column in range(3):
                top = pixels[row * 3 + column] == '1'
                bottom = row < 4 and pixels[(row + 1) * 3 + column] == '1'
                text.append('█' if top and bottom else '▀' if top else '▄' if bottom else ' ',
                            palette.accent if index < 4 else palette.text)
            text.append(' ')
        text.append('\n' if row < 4 else '')
    return text


@dataclass
class Row:
    kind: str  # group, file, batch, setting, folder, choice, note
    key: str
    data: dict = field(default_factory=dict)


class RowList(ScrollView, can_focus=True):
    """A list that only draws the rows on screen, so huge folders stay fast."""

    BINDINGS = [
        Binding('up,k', 'step(-1)', show=False), Binding('down,j', 'step(1)', show=False),
        Binding('pageup', 'page(-1)', show=False), Binding('pagedown', 'page(1)', show=False),
        Binding('home,g', 'edge(0)', show=False), Binding('end,G', 'edge(1)', show=False),
        Binding('enter', 'activate', show=False),
        Binding('tab', 'app.next_view(1)', show=False), Binding('shift+tab', 'app.next_view(-1)', show=False),
    ]

    class Moved(Message):
        pass

    class Activated(Message):
        pass

    def __init__(self, painter, **kwargs):
        super().__init__(**kwargs)
        self.painter = painter
        self.rows: list[Row] = []
        self.cursor = 0
        self.empty = ''  # Drawn here, so an empty list still keeps the keyboard focus.

    @property
    def current(self) -> Row | None:
        return self.rows[self.cursor] if 0 <= self.cursor < len(self.rows) else None

    def show(self, rows: list[Row], key: str | None = None) -> None:
        """Replace the rows, staying on `key` if it is still there."""
        self.rows = rows
        if key is not None:
            self.cursor = next((i for i, row in enumerate(rows) if row.key == key), self.cursor)
        self.cursor = max(0, min(self.cursor, len(rows) - 1))
        self.virtual_size = Size(0, len(rows))
        self.refresh()
        self.call_after_refresh(self._reveal)
        self.post_message(self.Moved())

    def _reveal(self) -> None:
        self.scroll_to_region(Region(0, self.cursor, 1, 1), animate=False, force=True)

    def move_to(self, index: int) -> None:
        index = max(0, min(index, len(self.rows) - 1))
        if index != self.cursor:
            self.cursor = index
            self._reveal()
            self.refresh()
            self.post_message(self.Moved())

    def action_step(self, by: int) -> None:
        self.move_to(self.cursor + by)

    def action_page(self, by: int) -> None:
        self.move_to(self.cursor + by * max(self.size.height - 1, 1))

    def action_edge(self, end: int) -> None:
        self.move_to(len(self.rows) - 1 if end else 0)

    def action_activate(self) -> None:
        if self.current:
            self.post_message(self.Activated())

    def on_click(self, event: events.Click) -> None:
        index = event.y + self.scroll_offset.y
        if index < len(self.rows):
            self.move_to(index)
            if event.chain == 2:
                self.action_activate()

    def on_focus(self) -> None:
        self.refresh()

    def on_blur(self) -> None:
        self.refresh()

    def render_line(self, y: int) -> Strip:
        index, width = y + self.scroll_offset.y, self.size.width
        palette = self.app.palette
        base = Style(color=palette.text, bgcolor=palette.bg)
        if index >= len(self.rows):
            lines = self.empty.split('\n') if not self.rows else []
            at = y - (self.size.height - len(lines)) // 2
            if 0 <= at < len(lines):
                style = base + Style(color=palette.muted)
                return Strip([Segment(lines[at].center(width), style)]).adjust_cell_length(width, style)
            return Strip.blank(width, base)
        selected = index == self.cursor
        if selected:
            base += Style(bgcolor=palette.raised)
        line = Text(end='', no_wrap=True)
        line.append((self.app.glyphs.cursor if selected else ' ') + ' ',
                    palette.accent if selected and self.has_focus else palette.faint)
        line.append_text(self.painter(self.rows[index], width - 3, selected))
        line.truncate(width, overflow='ellipsis')
        # Every segment needs a style of its own: Textual's NO_COLOR filter requires one.
        segments = Segment.apply_style(line.render(self.app.console), base)
        return Strip(segments).adjust_cell_length(width, base)


def columns(left: Text, right: Text, width: int, fill: str = ' ', style: str = '') -> Text:
    """Left text gives way first: the right-hand facts must stay readable."""
    left.truncate(max(width - right.cell_len - 2, 4), overflow='ellipsis')
    gap = width - left.cell_len - right.cell_len
    if fill != ' ' and gap > 3:
        left.append(' ').append(fill * (gap - 2), style).append(' ')
    else:
        left.append(' ' * max(gap, 1))
    return left.append_text(right)


class Flow(Widget):
    """Folder make-up at rest, and the progress bar while something runs."""

    def render(self) -> Text:
        app, width = self.app, self.size.width
        palette, glyphs = app.palette, app.glyphs
        if app.busy == 'scan':
            current, total, _ = app.progress
            if total:
                done = round(width * min(current / total, 1))
                return Text(glyphs.bar * done, palette.accent, end='').append(
                    glyphs.rule * (width - done), palette.line)
            at = int(time.monotonic() * 30) % (width + 12) - 12  # Size still unknown.
            return Text(''.join(glyphs.bar if at <= x < at + 12 else glyphs.rule for x in range(width)),
                        palette.accent, end='')
        fraction = 1.0
        if app.busy == 'apply':
            current, total, _ = app.progress
            fraction = current / total if total else 0.0
        parts = []
        if app.plan:
            parts = [(name, len(moves)) for name, moves in app.moving_groups()]
        return flow(parts, width, palette, glyphs, fraction)


class Tab(Static):
    def __init__(self, view: str):
        super().__init__(id=f'tab-{view}', classes='tab')
        self.view = view

    def on_click(self) -> None:
        self.app.action_view(self.view)


class Hint(Static):
    """A key and what it does. Clicking it does the same."""

    def __init__(self, key: str, label: str, palette: Palette):
        super().__init__(Text.assemble((key, palette.accent), ' ', (label, palette.muted)), classes='hint')
        self.key = {'space': 'space', 'enter': 'enter', 'esc': 'escape', '/': 'slash',
                    '?': 'question_mark'}.get(key, key)

    def on_click(self) -> None:
        self.app.simulate_key(self.key)


# ── Dialogs ──────────────────────────────────────────────────────────────────

class Dialog(ModalScreen):
    # A modal screen hides the app's own keys, so quitting is repeated here.
    BINDINGS = [Binding('escape', 'close', show=False), Binding('ctrl+c', 'app.quit', show=False, priority=True)]
    keys: list[tuple[str, str]] = []

    def action_close(self) -> None:
        self.dismiss(None)

    def hints(self) -> Horizontal:
        return Horizontal(*(Hint(key, label, self.app.palette) for key, label in self.keys), classes='hints')


class TextDialog(Dialog):
    """Shows some lines and, if `confirm` is given, asks for a yes."""

    BINDINGS = [Binding('enter,y', 'accept', show=False), Binding('n,q', 'close', show=False)]

    def __init__(self, title: str, body: Text, confirm: str = ''):
        super().__init__()
        self.heading, self.body, self.confirm = title, body, confirm
        self.keys = [('enter', confirm), ('esc', 'cancel')] if confirm else [('esc', 'close')]

    def compose(self) -> ComposeResult:
        with Vertical(classes='box') as box:
            box.border_title = self.heading
            with VerticalScroll(can_focus=True):
                yield Static(self.body)
            yield self.hints()

    def action_accept(self) -> None:
        self.dismiss(bool(self.confirm))


class PickFolder(Dialog):
    """Type a path or walk through folders; Enter always uses the path shown."""

    BINDINGS = [Binding('tab', 'descend', show=False, priority=True),
                Binding('shift+tab', 'ascend', show=False, priority=True),
                Binding('down', 'step(1)', show=False, priority=True),
                Binding('up', 'step(-1)', show=False, priority=True)]
    keys = [('enter', 'scan this folder'), ('tab', 'go in'), ('shift+tab', 'go up'), ('esc', 'cancel')]

    def __init__(self, start: Path, welcome: bool):
        super().__init__()
        self.start, self.welcome = start, welcome

    def compose(self) -> ComposeResult:
        with Vertical(classes='box tall') as box:
            box.border_title = 'Choose a folder'
            if self.welcome:
                yield Static(wordmark(self.app.palette, self.app.glyphs), id='wordmark')
                yield Static(Text('You see every move before it happens, and you can undo it after.',
                                  self.app.palette.muted), id='promise')
            yield Input(self._typed(self.start), id='path', select_on_focus=False)
            yield Static(id='problem')
            yield RowList(self._paint, id='folders')
            yield self.hints()

    def on_mount(self) -> None:
        self.query_one('#folders', RowList).can_focus = False
        self.query_one(Input).focus()

    @staticmethod
    def _typed(path: Path) -> str:
        text = str(path)
        return text if text.endswith(os.sep) else text + os.sep

    def _path(self) -> Path:
        return Path(self.query_one(Input).value.strip() or os.curdir).expanduser().absolute()

    def _paint(self, row: Row, width: int, selected: bool) -> Text:
        palette = self.app.palette
        if row.kind == 'note':
            return Text(row.key, palette.faint)
        name = Text(clean(row.data['name']), palette.text)
        return columns(name, Text(row.data.get('hint', ''), palette.faint), width)

    def on_input_changed(self, event: Input.Changed) -> None:
        typed = event.value.strip()
        path = self._path()
        at_folder = not typed or typed.endswith(('/', os.sep)) or typed == '~'
        parent, prefix = (path, '') if at_folder else (path.parent, path.name.casefold())
        rows, problem = [], ''
        try:
            with os.scandir(parent) as entries:
                for entry in entries:
                    if (entry.name.casefold().startswith(prefix)
                            and (prefix.startswith('.') or not entry.name.startswith('.'))
                            and entry.is_dir(follow_symlinks=False)):
                        rows.append(Row('folder', entry.path, {'name': entry.name + os.sep}))
        except OSError as error:
            problem = error.strerror or str(error)
        rows.sort(key=lambda row: row.data['name'].casefold())
        if at_folder and self.welcome and path == self.start:
            home = Path.home()
            usual = [home / name for name in ('Downloads', 'Desktop', 'Documents')]
            rows = [Row('folder', str(folder), {'name': short_path(folder), 'hint': 'shortcut'})
                    for folder in usual if folder.is_dir() and folder.parent != path] + rows
        listing = self.query_one('#folders', RowList)
        listing.cursor = 0
        listing.show(rows or [Row('note', '' if problem else 'No folders in here')])
        self.query_one('#problem', Static).update(Text(clean(problem), self.app.palette.bad))

    def _go(self, path) -> None:
        field = self.query_one(Input)
        field.value = self._typed(Path(path))
        field.cursor_position = len(field.value)

    def action_step(self, by: int) -> None:
        self.query_one('#folders', RowList).action_step(by)

    def action_descend(self) -> None:
        row = self.query_one('#folders', RowList).current
        if row and row.kind == 'folder':
            self._go(row.key)

    def action_ascend(self) -> None:
        self._go(self._path().parent)

    def on_row_list_activated(self) -> None:
        self.action_descend()

    def on_input_submitted(self) -> None:
        try:
            self.dismiss(Session.resolve(self._path()))
        except (OSError, ValueError, RuntimeError) as error:
            self.query_one('#problem', Static).update(Text(clean(error), self.app.palette.bad))


class PickCategory(Dialog):
    """Filter the existing folders, or type a new name to create one."""

    BINDINGS = [Binding('down', 'step(1)', show=False, priority=True),
                Binding('up', 'step(-1)', show=False, priority=True)]
    keys = [('enter', 'send here'), ('esc', 'cancel')]

    def __init__(self, title: str, categories: list[str], current: str):
        super().__init__()
        self.heading, self.categories, self.initial = title, categories, current

    def compose(self) -> ComposeResult:
        with Vertical(classes='box') as box:
            box.border_title = self.heading
            yield Input(placeholder='Filter, or type a new folder name', id='category')
            yield Static(id='problem')
            yield RowList(self._paint, id='folders')
            yield self.hints()

    def on_mount(self) -> None:
        self.query_one('#folders', RowList).can_focus = False
        self.query_one(Input).focus()
        self._fill('', self.initial)

    def _paint(self, row: Row, width: int, selected: bool) -> Text:
        palette = self.app.palette
        if row.kind == 'note':
            return Text(row.key, palette.faint)
        text = Text(self.app.glyphs.on + ' ', palette.category(row.key)).append(clean(row.key), palette.text)
        return text.append('  new folder', palette.faint) if row.data.get('new') else text

    def _fill(self, typed: str, key: str | None = None) -> None:
        rows = [Row('choice', name) for name in self.categories if typed.casefold() in name.casefold()]
        if typed and not any(typed.casefold() == name.casefold() for name in self.categories):
            rows.append(Row('choice', typed, {'new': True}))
        listing = self.query_one('#folders', RowList)
        listing.cursor = 0
        listing.show(rows, key)

    def on_input_changed(self, event: Input.Changed) -> None:
        self.query_one('#problem', Static).update('')
        if event.value.strip():
            self._fill(event.value.strip())
        else:
            self._fill('', self.initial)

    def action_step(self, by: int) -> None:
        self.query_one('#folders', RowList).action_step(by)

    def on_row_list_activated(self) -> None:
        self.on_input_submitted()

    def on_input_submitted(self) -> None:
        row = self.query_one('#folders', RowList).current
        if row:
            try:
                self.dismiss(validate_folder(row.key))
            except ValueError as error:
                self.query_one('#problem', Static).update(Text(str(error), self.app.palette.bad))


# ── Application ──────────────────────────────────────────────────────────────

VIEWS = {'organize': 'Organize', 'review': 'Review', 'history': 'History', 'settings': 'Settings'}

SETTINGS = [
    ('preset', 'Folders', {'simple': 'simple', 'detailed': 'detailed'},
     'Simple sorts into seven broad folders. Detailed adds separate ones such as Ebooks, Fonts, Web and 3D Models.'),
    ('recursive', 'Include subfolders', {False: 'off', True: 'on'},
     'Also collect files from folders inside this one. They all move into the category folders at the top level. '
     'Project folders such as .git and node_modules are always left alone.'),
    ('include_hidden', 'Include hidden files', {False: 'off', True: 'on'},
     'Hidden files often hold app settings, so they are left out unless you turn this on.'),
    ('conflicts', 'When a name is taken', {'rename': 'keep both', 'skip': 'leave in place'},
     'Keep both adds a number to the incoming file. Leave in place skips it. FluxSort never overwrites a file.'),
]


class FluxSortApp(App):
    TITLE = 'FluxSort'
    ENABLE_COMMAND_PALETTE = False
    HORIZONTAL_BREAKPOINTS = [(0, '-narrow'), (96, '-wide')]
    VERTICAL_BREAKPOINTS = [(0, '-short'), (22, '-high')]
    CSS = '''
    Screen { background: $background; color: $foreground; }
    * { scrollbar-size-vertical: 1; scrollbar-background: $background; scrollbar-background-hover: $background;
        scrollbar-background-active: $background; scrollbar-color: $line; scrollbar-color-hover: $muted;
        scrollbar-color-active: $primary; }
    #top { height: 1; margin: 1 2 0 2; }
    .tab { width: auto; padding: 0 1; margin-right: 1; color: $muted; }
    .tab:hover { color: $foreground; }
    .tab.active { background: $raised; color: $foreground; text-style: bold; }
    #place { width: 1fr; text-align: right; color: $muted; }
    Flow { height: 1; margin: 1 2; }
    #body { width: 100%; height: 1fr; padding: 0 1; }
    .panel { border: round $line; border-title-color: $muted; border-title-style: bold; padding: 0 1;
             background: $background; }
    .-ascii .panel, .-ascii .box { border: ascii $line; }
    .-square .panel { border: solid $line; }
    #main { width: 3fr; }
    #main:focus-within { border: round $primary; border-title-color: $primary; }
    .-square #main:focus-within { border: solid $primary; }
    .-ascii #main:focus-within { border: ascii $primary; }
    #side { width: 2fr; }
    #summary { height: auto; max-height: 60%; }
    #why { height: 1fr; }
    #why Static { width: 100%; height: auto; }
    .-narrow #body { layout: vertical; }
    .-narrow #main { width: 100%; height: 1fr; }
    .-narrow #side { width: 100%; height: 8; }
    .-narrow #summary, .-short.-narrow #side { display: none; }
    RowList { height: 1fr; background: $background; }
    Input { border: none; height: 1; padding: 0; background: $raised; color: $foreground; }
    Input:focus { border: none; }
    Input > .input--cursor { background: $primary; color: $background; text-style: none; }
    Input > .input--placeholder { color: $muted; }
    #filter { display: none; margin-bottom: 1; }
    #filter.open { display: block; }
    #foot { height: 1; margin: 0 2 0 2; }
    .hint { width: auto; margin-right: 3; }
    .hint:hover { text-style: underline; }
    ModalScreen { align: center middle; background: $background 60%; }
    .box { width: 76; max-width: 96%; height: auto; max-height: 90%; border: round $primary;
           border-title-color: $primary; border-title-style: bold; background: $background; padding: 1 2; }
    .-square .box { border: solid $primary; }
    .box.tall { height: 28; }
    .box VerticalScroll { height: auto; max-height: 28; background: $background; }
    .box RowList { height: 12; }
    .box.tall RowList { height: 1fr; }
    .box .hints { height: 1; margin-top: 1; }
    #wordmark { height: 3; margin-bottom: 1; }
    #promise { margin-bottom: 1; }
    #problem { height: auto; min-height: 1; }
    Toast { background: $raised; color: $foreground; padding: 1 2; }
    Toast.-information { border-left: outer $primary; }
    Toast.-warning { border-left: outer $warning; }
    Toast.-error { border-left: outer $error; }
    '''
    BINDINGS = [
        *(Binding(str(index), f"view('{view}')", show=False) for index, view in enumerate(VIEWS, 1)),
        Binding('space', 'toggle', show=False), Binding('c', 'category', show=False),
        Binding('right,l', 'fold(False)', show=False), Binding('left,h', 'fold(True)', show=False),
        Binding('a', 'apply', show=False), Binding('u', 'undo', show=False),
        Binding('o', 'open', show=False), Binding('r', 'rescan', show=False),
        Binding('slash', 'filter', show=False), Binding('escape', 'escape', show=False),
        Binding('t', 'theme', show=False), Binding('question_mark', 'help', show=False),
        Binding('q', 'quit', show=False), Binding('ctrl+c', 'quit', show=False, priority=True),
    ]

    def __init__(self, session: Session, folder: Path | None = None, ascii_only: bool = False):
        super().__init__()
        self.session, self.folder = session, folder
        self.glyphs = pick_glyphs(ascii_only)
        self.palette = PALETTES[session.theme]
        self.plan: dict | None = None
        self.batches: list[dict] = []
        self.view = 'organize'
        self.folded: set[str] = set()
        self.keys_seen: dict[str, str] = {}  # The row last selected in each view.
        self.busy = ''
        self.progress = (0, 0, '')
        self.cancel = threading.Event()
        self.leaving = False
        for palette in PALETTES.values():
            self.register_theme(Theme(
                name=palette.name, dark=palette.dark, primary=palette.accent, background=palette.bg,
                surface=palette.bg, panel=palette.raised, foreground=palette.text, success=palette.good,
                warning=palette.warn, error=palette.bad, secondary=palette.muted, accent=palette.accent,
                variables={'line': palette.line, 'muted': palette.muted, 'raised': palette.raised}))
        self.theme = self.palette.name

    def get_theme_variable_defaults(self) -> dict[str, str]:
        # The stylesheet is first parsed before our own theme is active.
        palette = PALETTES['copper']
        return {'line': palette.line, 'muted': palette.muted, 'raised': palette.raised}

    def compose(self) -> ComposeResult:
        with Horizontal(id='top'):
            for view in VIEWS:
                yield Tab(view)
            yield Static(id='place')
        yield Flow()
        with Horizontal(id='body'):
            with Vertical(id='main', classes='panel'):
                yield Input(placeholder='Filter by name or folder', id='filter')
                yield RowList(self.paint, id='rows')
            with Vertical(id='side'):
                yield Static(id='summary', classes='panel')
                with VerticalScroll(id='why', classes='panel', can_focus=False):
                    yield Static(id='detail')
        yield Horizontal(id='foot')

    def on_mount(self) -> None:
        if self.glyphs.bar == '#':
            self.add_class('-ascii')
        elif os.name == 'nt' and not os.environ.get('WT_SESSION'):
            self.add_class('-square')  # The old console font has no rounded corners.
        self.query_one('#summary').border_title = 'Folder'
        self.query_one('#why').border_title = 'Details'
        self._close_filter()
        self.set_interval(1 / 12, self.tick)
        self.redraw()
        if self.folder:
            self.scan(self.folder)
        else:
            self.choose_folder(Path.cwd(), welcome=True)

    @property
    def rows(self) -> RowList:
        # Look on the base screen: a dialog may be on top.
        return self.screen_stack[0].query_one('#rows', RowList)

    def part(self, selector: str, kind=Static):
        return self.screen_stack[0].query_one(selector, kind)

    def say(self, message, severity: str = 'information') -> None:
        self.clear_notifications()  # "Press u to undo" must not outlive the undo.
        self.notify(clean(message), severity=severity, timeout=5, markup=False)

    # ── Drawing ──────────────────────────────────────────────────────────────

    def redraw(self, key: str | None = None) -> None:
        listing = self.rows
        query = self.part('#filter', Input).value.strip().casefold()
        rows = getattr(self, f'_{self.view}_rows')(query)
        listing.empty = self._empty_text(query) if not rows else ''
        listing.show(rows, key or self.keys_seen.get(self.view))
        main = self.part('#main', Vertical)
        main.border_title = {'organize': 'Plan', 'review': 'Needs your call', 'history': 'Past batches',
                             'settings': 'Settings'}[self.view]
        main.border_subtitle = ''
        if query and self.view in ('organize', 'review'):
            main.border_subtitle = count(sum(row.kind == 'file' for row in rows), 'match')
        self._draw_top()
        self._draw_summary()
        self._draw_foot()
        self.part('Flow', Flow).refresh()

    def _empty_text(self, query: str) -> str:
        if self.busy == 'scan':
            return 'Reading the folder' + self.glyphs.more
        if query:
            return 'Nothing matches that filter.\nesc clears it.'
        if self.folder is None:
            return 'No folder open yet.\nPress o to choose one.'
        if self.plan is None:
            return 'This folder has not been read.\nPress r to scan it.'
        if self.view == 'review':
            return 'Nothing needs a decision.\nEvery file has a clear home.'
        if self.view == 'history':
            return 'FluxSort has not moved anything in this folder.'
        waiting = len(in_review(self.plan))
        if waiting:
            return f'No clear moves, but {count(waiting, "file")} could use your help.\nPress 2 to review.'
        return 'Nothing to sort here.\nPress o to choose another folder.'

    def _draw_top(self) -> None:
        palette = self.palette
        badges = {'review': len(in_review(self.plan)) if self.plan else 0}
        narrow, used = self.size.width < 84, 4
        for index, (view, label) in enumerate(VIEWS.items(), 1):
            active = view == self.view
            tab = self.part(f'#tab-{view}')
            tab.set_class(active, 'active')
            text = Text(f'{index} ', palette.accent if active else palette.faint)
            text.append(label[:3] if narrow and not active else label)
            if badges.get(view):
                text.append(f' {badges[view]}', palette.warn)
            tab.update(text)
            used += text.cell_len + 3
        room = self.size.width - used - 1
        self.part('#place').update(Text(short_path(self.folder, room) if self.folder and room > 8 else '', no_wrap=True))

    def _draw_summary(self) -> None:
        palette, glyphs, text = self.palette, self.glyphs, Text()
        if self.busy:
            current, total, label = self.progress
            text.append(f'{label}{glyphs.more}', palette.text)
            if total:
                text.append(f'\n{current:,} of {total:,}', palette.muted)
            text.append('\n' + ('esc to stop' if self.busy != 'undo' else 'this cannot be interrupted'), palette.faint)
        elif self.plan:
            moving, waiting = ready(self.plan), in_review(self.plan)
            groups = self.moving_groups()
            text.append(f'{count(len(moving), "file")} to move', f'bold {palette.text}')
            text.append(f'  {size(weight(moving))}', palette.muted)
            width = max((len(name) for name, _ in groups), default=0)
            for name, moves in groups:
                text.append(f'\n{glyphs.on} ', palette.category(name))
                text.append(clean(name).ljust(width), palette.text)
                text.append(f'  {len(moves):>5,}  {size(weight(moves)):>8}', palette.muted)
            idle = len(self.plan['moves']) - len(moving) - len(waiting)
            facts = [(len(waiting), 'need your call', palette.warn), (idle, 'staying put', palette.muted),
                     (len(self.plan['errors']), 'not read', palette.warn)]
            if any(number for number, _, _ in facts):
                text.append('\n')
            for number, label, color in facts:
                if number:
                    text.append(f'\n{number:,} {label}', color)
        else:
            text.append('Nothing moves until you approve it.', palette.muted)
        self.part('#summary').update(text)

    def _draw_foot(self) -> None:
        if self.busy:
            hints = [('esc', 'stop')] if self.busy != 'undo' else []
        elif self.view == 'organize':
            hints = [('a', f'apply {len(ready(self.plan)):,}')] if self.plan and ready(self.plan) else []
            if self.plan and self.rows.rows:
                hints += [('space', 'move or stay'), ('c', 'change folder'), ('/', 'filter')]
        elif self.view == 'review':
            hints = [('enter', 'choose folder'), ('/', 'filter')] if self.rows.rows else []
        elif self.view == 'history':
            hints = [('enter', 'undo this batch')] if self.rows.rows else []
        else:
            hints = [('enter', 'change')]
        if not self.busy:
            hints += [('o', 'open'), ('?', 'all keys')]
        hints.append(('q', 'quit'))
        # When space runs out, keep the main action and the key that lists the rest.
        while len(hints) > 2 and sum(len(key) + len(label) + 4 for key, label in hints) > self.size.width - 2:
            hints.pop() if hints[-1][0] == 'q' else hints.pop(-2)
        signature = (self.palette.name, tuple(hints))
        if signature != getattr(self, '_foot', None):
            self._foot = signature
            self._fill_foot(hints)

    @work(exclusive=True, group='foot')
    async def _fill_foot(self, hints) -> None:
        foot = self.part('#foot', Horizontal)
        async with foot.batch():
            await foot.remove_children()
            await foot.mount_all([Hint(key, label, self.palette) for key, label in hints])

    def _draw_detail(self) -> None:
        row, palette, glyphs = self.rows.current, self.palette, self.glyphs
        text = Text()
        if row is None:
            self.part('#detail').update(text)
            return
        data = row.data
        if row.kind == 'group':
            text.append(clean(row.key), f'bold {palette.category(row.key)}')
            text.append(f'\n{count(len(data["moves"]), "file")}  {size(weight(data["moves"]))}', palette.muted)
            if (Path(self.plan['root']) / row.key).is_dir():
                text.append('\n\nThis folder already exists. New files join what is there.', palette.muted)
            else:
                text.append('\n\nThis folder will be created.', palette.muted)
        elif row.kind == 'file':
            self._describe_file(data, text)
        elif row.kind == 'batch':
            word, role = batch_state(data)
            text.append(when(data['created_at']), f'bold {palette.text}')
            text.append(f'\n{word}', getattr(palette, role))
            shown = [m for m in data['moves'] if m['status'] in ('completed', 'legacy')]
            text.append(f'\n{count(len(shown), "file")} moved\n', palette.muted)
            for name, moves in by_folder(shown).items():
                text.append(f'\n{glyphs.on} ', palette.category(name)).append(clean(name), palette.text)
                text.append(f'  {len(moves):,}', palette.muted)
                for move in moves[:4]:
                    text.append(f'\n  {clean(Path(move["source"]).name)}', palette.muted)
                if len(moves) > 4:
                    text.append(f'\n  and {len(moves) - 4:,} more', palette.faint)
            for error in data['errors'][:5]:
                text.append(f'\n\n{clean(error)}', palette.warn)
        elif row.kind == 'setting':
            text.append(data['label'], f'bold {palette.text}').append(f'\n\n{data["help"]}', palette.muted)
        self.part('#detail').update(text)
        self.part('#why', VerticalScroll).scroll_home(animate=False)

    def _describe_file(self, move: dict, text: Text) -> None:
        palette, glyphs = self.palette, self.glyphs
        source, destination = Path(move['source']), Path(move['destination'])
        root, color = Path(self.plan['root']), palette.category(move['category'])
        text.append(clean(source.name), f'bold {palette.text}')
        text.append(f'\n{size(move["snapshot"]["size"])}  changed '
                    f'{time.strftime("%d %b %Y", time.localtime(move["snapshot"]["mtime_ns"] / 1e9))}', palette.muted)
        if source.parent != root:
            text.append(f'\nfrom {clean(source.parent.relative_to(root))}', palette.muted)
        if move['action'] == 'move':
            text.append(f'\n\n{glyphs.arrow} ', palette.faint)
            text.append(clean(move['category']) + os.sep, color).append(clean(destination.name), palette.text)
        else:
            text.append('\n\nStays where it is', palette.warn if move['action'] == 'review' else palette.muted)
        if move['conflict']:
            text.append(f'\n{clean(move["conflict"])}', palette.warn)
        reason = move['reason']
        if reason.startswith(USER_CHOICE):
            text.append('\n\nYour choice', palette.accent)
            reason = reason[len(USER_CHOICE):]
        else:
            # Confidence is a heuristic, so show a coarse word rather than a percentage.
            level = move['confidence']
            word, tone = (('Strong match', palette.good) if level >= 0.85 else
                          ('Likely match', palette.warn) if level >= 0.5 else ('Unsure', palette.bad))
            filled = 3 if level >= 0.85 else 2 if level >= 0.5 else 1
            text.append('\n\n' + glyphs.on * filled, tone).append(glyphs.off * (3 - filled), palette.faint)
            text.append(f' {word}', tone)
        text.append(f'\n{clean(reason)}', palette.muted)

    def paint(self, row: Row, width: int, selected: bool) -> Text:
        palette, glyphs, data = self.palette, self.glyphs, row.data
        if row.kind == 'group':
            color = palette.category(row.key)
            left = Text(f'{glyphs.closed if data["folded"] else glyphs.open} ', color)
            left.append(clean(row.key), f'bold {color}')
            moving = sum(move['action'] == 'move' for move in data['moves'])
            total = len(data['moves'])
            number = f'{total:,}' if moving == total else f'{moving:,} of {total:,}'
            return columns(left, Text(f'{number:>5}  {size(weight(data["moves"])):>8}', palette.muted), width,
                           glyphs.rule, palette.line)
        if row.kind == 'file':
            moving = data['action'] == 'move'
            mark = '?' if data['action'] == 'review' else glyphs.on if moving else glyphs.off
            left = Text('  ' if self.view == 'organize' else '')
            left.append(mark + ' ', palette.warn if mark == '?' else
                        palette.category(data['category']) if moving else palette.faint)
            left.append(clean(Path(data['source']).name), palette.text if data['action'] != 'skip' else palette.faint)
            right = Text()
            if data['conflict']:
                right.append('renamed  ' if moving else 'name taken  ' if data['action'] == 'skip' else '', palette.warn)
            return columns(left, right.append(f'{size(data["snapshot"]["size"]):>8}', palette.faint), width)
        if row.kind == 'batch':
            word, role = batch_state(data)
            moved = sum(move['status'] in ('completed', 'legacy') for move in data['moves'])
            left = Text(when(data['created_at']).ljust(18), palette.muted if word == 'undone' else palette.text)
            left.append(f'  {count(moved, "file")}', palette.muted)
            return columns(left, Text(word, getattr(palette, role)), width)
        return columns(Text(data['label'], palette.text), Text(data['value'], palette.accent), width)

    def moving_groups(self) -> list[tuple[str, list[dict]]]:
        """Files about to move, in the plan's folder order so edits never reshuffle it."""
        listed = by_folder([move for move in self.plan['moves'] if move['action'] != 'review' and not settled(move)])
        groups = ((name, [move for move in moves if move['action'] == 'move']) for name, moves in listed.items())
        return [(name, moves) for name, moves in groups if moves]

    # ── Rows ─────────────────────────────────────────────────────────────────

    @staticmethod
    def _matches(move: dict, query: str) -> bool:
        return not query or query in f'{Path(move["source"]).name}\n{move["category"]}'.casefold()

    def _organize_rows(self, query: str) -> list[Row]:
        if not self.plan:
            return []
        shown = [move for move in self.plan['moves']
                 if move['action'] != 'review' and not settled(move) and self._matches(move, query)]
        rows = []
        # Order by size of group ignoring ticks, so nothing jumps while you edit.
        for name, moves in by_folder(shown).items():
            folded = name in self.folded and not query
            rows.append(Row('group', name, {'moves': moves, 'folded': folded}))
            if not folded:
                rows.extend(Row('file', move['id'], move) for move in moves)
        return rows

    def _review_rows(self, query: str) -> list[Row]:
        return [Row('file', move['id'], move) for move in in_review(self.plan) if self._matches(move, query)
                ] if self.plan else []

    def _history_rows(self, query: str) -> list[Row]:
        return [Row('batch', batch['id'], batch) for batch in self.batches]

    def _settings_rows(self, query: str) -> list[Row]:
        options = self.session.options
        rows = [Row('setting', key, {'label': label, 'value': words[options[key]], 'help': note})
                for key, label, words, note in SETTINGS]
        rows.append(Row('setting', 'theme', {'label': 'Theme', 'value': self.palette.label,
                                             'help': 'Press t anywhere to switch.'}))
        active = sum(bool(rule.get('enabled', True)) for rule in options['rules'])
        rows.append(Row('setting', 'rules', {
            'label': 'Your rules', 'value': f'{active} on',
            'help': 'Rules send files to a folder by extension, name or content. They apply here too, '
                    'and you edit them in the desktop app.'}))
        return rows

    def on_row_list_moved(self) -> None:
        if len(self.screen_stack) == 1 and self.rows.current:
            self.keys_seen[self.view] = self.rows.current.key
        self._draw_detail()

    def on_row_list_activated(self) -> None:
        row = self.rows.current
        if row.kind == 'group':
            self.action_fold(None)
        elif row.kind == 'file':
            self.action_category() if self.view == 'review' else self.action_toggle()
        elif row.kind == 'batch':
            self.action_undo()
        elif row.kind == 'setting':
            self._change_setting(row.key)

    def on_resize(self) -> None:
        # The new size is only known once the resize has been laid out.
        self.call_after_refresh(self._draw_top)
        self.call_after_refresh(self._draw_foot)

    def tick(self) -> None:
        if self.busy:
            self._draw_summary()
            self.part('Flow', Flow).refresh()

    # ── Navigation ───────────────────────────────────────────────────────────

    def action_view(self, view: str) -> None:
        if view == self.view:
            return
        self.view = view
        self._close_filter()
        self.rows.cursor = 0
        self.redraw()

    def action_next_view(self, by: int) -> None:
        names = list(VIEWS)
        self.action_view(names[(names.index(self.view) + by) % len(names)])

    def action_filter(self) -> None:
        if self.view in ('organize', 'review') and self.plan:
            field = self.part('#filter', Input)
            field.add_class('open')
            field.can_focus = True
            field.focus()

    def _close_filter(self) -> None:
        field = self.part('#filter', Input)
        field.value = ''
        field.remove_class('open')
        field.can_focus = False
        self.rows.focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == 'filter':
            self.redraw()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == 'filter':
            self._close_filter() if not event.value.strip() else self.rows.focus()

    def action_escape(self) -> None:
        if self.part('#filter', Input).has_class('open'):
            self._close_filter()
        elif self.busy in ('scan', 'apply'):
            self.cancel.set()

    def action_fold(self, fold: bool | None) -> None:
        row = self.rows.current
        if self.view != 'organize' or row is None:
            return
        name = row.key if row.kind == 'group' else row.data['category']
        if fold is None:
            fold = name not in self.folded
        if fold == (name in self.folded) and row.kind == 'group':
            return
        (self.folded.add if fold else self.folded.discard)(name)
        self.redraw(name if fold else None)

    def action_theme(self) -> None:
        names = list(PALETTES)
        name = names[(names.index(self.palette.name) + 1) % len(names)]
        self.palette = PALETTES[name]
        self.theme = name
        self.session.set_theme(name)
        self.redraw()

    def action_help(self) -> None:
        palette, text = self.palette, Text()
        for heading, keys in (
                ('Get around', [('1-4, tab', 'switch view'), ('up down, j k', 'move'), ('left right, h l', 'fold or unfold a folder'),
                                ('/', 'filter'), ('o', 'open another folder'), ('r', 'scan again')]),
                ('Shape the plan', [('space', 'move this file, or leave it where it is'),
                                    ('c', 'send it to a different folder')]),
                ('Make it real', [('a', 'apply the plan'), ('u', 'undo the latest batch')]),
                ('Everything else', [('t', 'next theme'), ('esc', 'stop, close or clear'), ('q', 'quit')])):
            text.append(('\n\n' if text else '') + heading, f'bold {palette.text}')
            for key, label in keys:
                text.append(f'\n  {key:<18}', palette.accent).append(label, palette.muted)
        text.append(f'\n\nFluxSort {__version__}. On a folder heading, space and c act on the whole folder.', palette.faint)
        self.push_screen(TextDialog('Keys', text))

    async def action_quit(self) -> None:
        if self.busy in ('apply', 'undo'):
            # Let the file in flight finish and be recorded before leaving.
            if not self.leaving:
                self.leaving = True
                self.say('Finishing the current file, then closing.')
            self.cancel.set()
            return
        self.cancel.set()
        self.exit()

    # ── Editing the plan ─────────────────────────────────────────────────────

    def _selected_moves(self) -> list[dict]:
        row = self.rows.current
        if self.busy or row is None or row.kind not in ('group', 'file'):
            return []
        return row.data['moves'] if row.kind == 'group' else [row.data]

    def _revise(self, moves: list[dict], action: str, category: str | None = None) -> bool:
        change = {'action': action, **({'category': category} if category else {})}
        try:
            self.plan = self.session.revise(self.plan, [{'id': move['id'], **change} for move in moves])
            return True
        except (OSError, ValueError) as error:
            self.say(error, 'error')
            return False

    def action_toggle(self) -> None:
        if self.view == 'settings' and self.rows.current:
            self._change_setting(self.rows.current.key)
            return
        moves = self._selected_moves()
        if self.view != 'organize' or not moves:
            return
        row = self.rows.current
        action = 'skip' if any(move['action'] == 'move' for move in moves) else 'move'
        if self._revise(moves, action):
            self.redraw()
            after = self.rows.current
            if row.kind == 'file' and after and after.key == row.key:
                if action == 'move' and after.data['action'] != 'move':
                    self.say(after.data['conflict'] or 'This file has to stay where it is.', 'warning')
                else:
                    self.rows.action_step(1)

    def action_category(self) -> None:
        moves = self._selected_moves()
        if not moves:
            return
        title = clean(Path(moves[0]['source']).name) if len(moves) == 1 else count(len(moves), 'file')
        # The border title is markup, and file names may contain brackets.
        title = ('Where should ' + title[:44] + ' go?').replace('[', '\\[')
        row, at = self.rows.current, self.rows.cursor

        def done(category: str | None) -> None:
            if category and self._revise(moves, 'move', category):
                if self.view == 'review' and not in_review(self.plan):
                    self.say('That was the last one. Every file has a place.')
                    self.view = 'organize'
                    self.redraw(moves[0]['id'])
                    return
                self.keys_seen.pop(self.view, None)
                self.redraw(category if row.kind == 'group' else None)
                if self.view == 'review':
                    self.rows.move_to(at)

        self.push_screen(PickCategory(title, self.plan['categories'], moves[0]['category']), done)

    def _change_setting(self, key: str) -> None:
        if key == 'theme':
            self.action_theme()
            return
        if self.busy or key == 'rules':
            return
        values = list(next(words for name, _, words, _ in SETTINGS if name == key))
        current = self.session.options[key]
        if not self.session.set_option(key, values[(values.index(current) + 1) % len(values)]):
            self.say('Changed for now, but this could not be saved.', 'warning')
        self.redraw()
        if self.folder:
            self.scan(self.folder)

    # ── Work ─────────────────────────────────────────────────────────────────

    def choose_folder(self, start: Path, welcome: bool = False) -> None:
        def done(folder: Path | None) -> None:
            if folder:
                self._close_filter()
                self.view = 'organize'
                self.scan(folder)

        self.push_screen(PickFolder(start, welcome), done)

    def action_open(self) -> None:
        if not self.busy:
            self.choose_folder(self.folder or Path.cwd())

    def action_rescan(self) -> None:
        if self.folder and not self.busy:
            self.scan(self.folder)

    def _start(self, kind: str, label: str) -> None:
        self.busy, self.progress = kind, (0, 0, label)
        self.cancel = threading.Event()

    def _back(self, callback, *args) -> None:
        """Return to the interface thread, unless it has already gone."""
        try:
            self.call_from_thread(callback, *args)
        except RuntimeError:
            pass

    def scan(self, folder: Path) -> None:
        if folder != self.folder or self.plan is None:
            self.plan, self.batches, self.folded, self.keys_seen = None, [], set(), {}
        self.folder = folder
        self._start('scan', 'Reading folder')
        self.redraw()
        self._scan(folder, self.cancel)

    @work(thread=True, group='io')
    def _scan(self, folder: Path, cancel: threading.Event) -> None:
        plan = batches = problem = None
        try:
            plan = self.session.scan(folder, lambda *now: setattr(self, 'progress', now), cancel)
        except ScanCancelled:
            problem = 'Scan stopped. Press r to start again.'
        except Exception as error:  # Show it; a traceback would tear down the screen.
            problem = error
        if plan:
            try:
                batches = self.session.history(folder)
            except Exception as error:
                problem = f'History could not be read: {error}'
        self._back(self._scanned, plan, batches, problem)

    def _scanned(self, plan, batches, problem) -> None:
        self.busy = ''
        if plan:
            self.plan, self.batches = plan, batches or []
        if problem:
            self.say(problem, 'warning')
        self.redraw()

    def action_apply(self) -> None:
        if self.busy or not self.plan:
            return
        moves, palette, glyphs = ready(self.plan), self.palette, self.glyphs
        if not moves:
            self.say('No files are ready to move.')
            return
        text = Text()
        groups = by_folder(moves)
        width = max(len(name) for name in groups)
        for name, group in groups.items():
            text.append(f'{glyphs.on} ', palette.category(name)).append(clean(name).ljust(width), palette.text)
            text.append(f'  {len(group):>5,}  {size(weight(group)):>8}\n', palette.muted)
        renamed = sum(bool(move['conflict']) for move in moves)
        if renamed:
            text.append(f'\n{count(renamed, "file")} will get a number because the name is taken.', palette.warn)
        waiting = len(in_review(self.plan))
        if waiting:
            text.append(f'\n{count(waiting, "file")} still in Review will stay where they are.', palette.warn)
        text.append('\nNothing is overwritten. Press u afterwards to put everything back.', palette.muted)
        title = f'Move {count(len(moves), "file")} into {count(len(groups), "folder")}?'
        self.push_screen(TextDialog(title, text, 'move them'), lambda yes: self._begin_apply() if yes else None)

    def _begin_apply(self) -> None:
        self._start('apply', 'Moving files')
        self.redraw()
        self._work(lambda: self.session.apply(
            self.plan, lambda current, total: setattr(self, 'progress', (current, total, 'Moving files')),
            self.cancel), self._applied)

    def _applied(self, batch: dict) -> None:
        moved, failed = batch['successful_moves'], batch['failed_moves']
        if failed:
            self._show_errors(f'Moved {moved:,}, left {failed:,} in place', batch['errors'])
        elif batch['status'] == 'cancelled':
            self.say(f'Stopped. {count(moved, "file")} moved; u puts them back.', 'warning')
        else:
            self.say(f'Moved {count(moved, "file")}. Press u to put everything back.')

    def action_undo(self) -> None:
        if self.busy or not self.folder:
            return
        row = self.rows.current
        batch = row.data if self.view == 'history' and row else next(filter(batch_undoable, self.batches), None)
        if batch is None or not batch_undoable(batch):
            self.say('There is nothing to undo here.' if batch is None or batch['undo_status'] == 'undone'
                     else 'This batch has no verified moves to undo.')
            return
        self._start('undo', 'Checking files')
        self.redraw()
        self._work(lambda: self.session.preview_undo(self.folder, batch['id']),
                   lambda preview: self._confirm_undo(batch, preview), rescan=False)

    def _confirm_undo(self, batch: dict, preview: dict) -> None:
        palette, text = self.palette, Text()
        number = len(preview['ready'])
        text.append(f'From {when(batch["created_at"])}. Files go back to where they were; '
                    'folders FluxSort created are kept.', palette.muted)
        if preview['conflicts']:
            text.append(f'\n\n{count(len(preview["conflicts"]), "file")} cannot go back safely:', palette.warn)
            for conflict in preview['conflicts'][:8]:
                text.append(f'\n  {clean(Path(conflict["source"]).name)}', palette.text)
                text.append(f'\n    {clean(conflict["error"])}', palette.muted)
        if not number:
            self.push_screen(TextDialog('Nothing can be put back', text))
            return

        def done(yes) -> None:
            if yes:
                self._start('undo', 'Putting files back')
                self.redraw()
                self._work(lambda: self.session.undo(self.folder, batch['id']), self._undone)

        self.push_screen(TextDialog(f'Put {count(number, "file")} back?', text, 'put them back'), done)

    def _undone(self, batch: dict) -> None:
        if batch['failed_undos']:
            self._show_errors(f'Put back {batch["successful_undos"]:,}, {batch["failed_undos"]:,} could not return',
                              batch['undo_errors'])
        else:
            self.say(f'Put {count(batch["successful_undos"], "file")} back.')

    def _show_errors(self, title: str, errors: list[str]) -> None:
        text = Text('\n\n'.join(clean(error) for error in dict.fromkeys(errors)), self.palette.muted)
        self.push_screen(TextDialog(title, text))

    @work(thread=True, group='io')
    def _work(self, job, done, rescan: bool = True) -> None:
        try:
            result, problem = job(), None
        except Exception as error:
            result, problem = None, error
        self._back(self._finished, result, problem, done, rescan)

    def _finished(self, result, problem, done, rescan: bool) -> None:
        self.busy = ''
        if self.leaving:
            self.exit()
            return
        if problem is not None:
            self.say(problem, 'error')
        if rescan:
            self.scan(self.folder)
        else:
            self.redraw()
        if problem is None:
            done(result)


def run(session: Session, folder: Path | None = None, ascii_only: bool = False) -> int:
    app = FluxSortApp(session, folder, ascii_only)
    app.run()
    return app.return_code or 0

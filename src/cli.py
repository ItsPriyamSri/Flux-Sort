"""Command-line entry point: the full-screen app, one-shot commands, plain prompts."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn
from rich.text import Text

from . import __version__
from .file_scanner import ScanCancelled
from .operation_store import JournalError
from .terminal import (PALETTES, Session, batch_state, batch_undoable, by_folder, clean, count, flow, in_review,
                       pick_glyphs, ready, settled, short_path, size, weight, when)

COMMANDS = ('scan', 'sort', 'history', 'undo')

OVERVIEW = '''\
commands:
  fluxsort [FOLDER]          open the full-screen app
  fluxsort scan [FOLDER]     show what would move, change nothing
  fluxsort sort [FOLDER]     show the plan, ask, then move files
  fluxsort undo [FOLDER]     put the latest batch back
  fluxsort history [FOLDER]  list past batches

FOLDER defaults to the current one. To open a folder that shares a name
with a command, write it as a path: fluxsort ./scan

examples:
  fluxsort ~/Downloads
  fluxsort scan ~/Downloads --json
  fluxsort sort ~/Downloads --yes

Run "fluxsort COMMAND --help" for the options of one command.
'''


class Failure(Exception):
    """Something to tell the user in one line, without a traceback."""


class Printer:
    """Styled when it reaches a terminal, clean text when piped."""

    def __init__(self, session: Session, ascii_only: bool = False):
        self.palette = PALETTES[session.theme]
        self.glyphs = pick_glyphs(ascii_only)
        self.out = Console(highlight=False, markup=False, emoji=False)
        self.err = Console(stderr=True, highlight=False, markup=False, emoji=False)

    def line(self, *parts) -> None:
        """Print (text, palette role) pairs. Roles may also be raw styles."""
        text = Text('  ' if parts else '')
        for part in parts:
            words, role = part if isinstance(part, tuple) else (part, 'text')
            text.append(words, self.style(role))
        self.out.print(text, soft_wrap=True)

    def style(self, role: str) -> str:
        if role == 'text':
            return ''  # The terminal's own foreground suits any background.
        weight_, _, name = role.rpartition(' ')
        return f'{weight_} {getattr(self.palette, name, name)}'.strip()

    def problem(self, message) -> None:
        self.err.print(Text(f'fluxsort: {clean(message)}', self.palette.bad), soft_wrap=True)

    def busy(self, label: str):
        return Progress(TextColumn('  ' + label), BarColumn(bar_width=32, complete_style=self.palette.accent,
                                                            finished_style=self.palette.accent,
                                                            pulse_style=self.palette.accent),
                        TextColumn('{task.completed:,.0f}'), console=self.err, transient=True,
                        disable=not self.err.is_terminal)

    def track(self, label: str, job):
        with self.busy(label) as bar:
            task = bar.add_task('', total=None)
            return job(lambda current, total, *_: bar.update(task, completed=current, total=total))

    # ── Reports ──────────────────────────────────────────────────────────────

    def plan(self, plan: dict, everything: bool = False) -> None:
        moving, waiting = ready(plan), in_review(plan)
        groups = by_folder(moving)
        self.line()
        self.line((short_path(plan['root']), 'bold'), (f'  {count(len(plan["moves"]), "file")}', 'muted'))
        if moving:
            strip = flow([(name, len(moves)) for name, moves in groups.items()],
                         max(min(self.out.width - 4, 72), 8), self.palette, self.glyphs)
            self.out.print(Text('  ').append_text(strip), soft_wrap=True)
            self.line()
        width = max((len(name) for name in groups), default=0)
        for name, moves in groups.items():
            self.line((self.glyphs.on + ' ', self.palette.category(name)), clean(name).ljust(width),
                      (f'  {len(moves):>6,}  {size(weight(moves)):>8}', 'muted'),
                      *([] if everything else [('  ' + self._sample(moves, width), 'faint')]))
            if everything:
                for move in moves:
                    self.line(('    ' + self._name(move, plan), 'text'),
                              (f'  {clean(move["conflict"])}' if move['conflict'] else '', 'warn'))
        if not moving:
            self.line('Nothing to move.')
        if waiting:
            self.line()
            self.line((f'{count(len(waiting), "file")} left for you to decide', 'warn'))
            for move in waiting if everything else waiting[:5]:
                self.line('  ' + self._name(move, plan), (f'  {clean(move["conflict"] or move["reason"])}', 'muted'))
            if not everything and len(waiting) > 5:
                self.line((f'  and {len(waiting) - 5:,} more', 'faint'))
        left = sum(move['action'] == 'skip' and not settled(move) for move in plan['moves'])
        if left:
            self.line((f'{count(left, "file")} left in place because the name is taken', 'muted'))
        if plan['errors']:
            self.line((f'{count(len(plan["errors"]), "item")} not read', 'warn'),
                      ('' if everything else '  --all lists them', 'faint'))
            if everything:
                for error in plan['errors']:
                    self.line(('  ' + clean(error), 'muted'))
        self.line()

    def _sample(self, moves: list[dict], used: int) -> str:
        room, names = self.out.width - used - 26, []
        for move in moves[:3]:
            name = clean(Path(move['source']).name)
            if len(', '.join([*names, name])) > room:
                break
            names.append(name)
        rest = len(moves) - len(names)
        return ', '.join(names) + (f'{", +" if names else ""}{rest:,}' if rest and names else '')

    @staticmethod
    def _name(move: dict, plan: dict) -> str:
        return clean(Path(move['source']).relative_to(plan['root']))

    def applied(self, batch: dict, undo_hint: str) -> None:
        self.line((f'Moved {count(batch["successful_moves"], "file")}.', 'good'),
                  (f'  Put them back with: {undo_hint}' if batch['successful_moves'] and undo_hint else '', 'muted'))
        if batch['failed_moves']:
            self.line((f'{count(batch["failed_moves"], "file")} left in place:', 'warn'))
        self.errors(batch['errors'])

    def undone(self, batch: dict) -> None:
        self.line((f'Put {count(batch["successful_undos"], "file")} back.', 'good'))
        if batch['failed_undos']:
            self.line((f'{count(batch["failed_undos"], "file")} could not go back safely:', 'warn'))
        self.errors(batch['undo_errors'])

    def errors(self, errors: list[str]) -> None:
        for error in errors[:10]:
            self.line(('  ' + clean(error), 'muted'))
        if len(errors) > 10:
            self.line((f'  and {len(errors) - 10:,} more', 'faint'))

    def history(self, batches: list[dict]) -> None:
        self.line()
        for index, batch in enumerate(batches, 1):
            word, role = batch_state(batch)
            moved = sum(move['status'] in ('completed', 'legacy') for move in batch['moves'])
            self.line((f'{index:>2}  ', 'muted'), when(batch['created_at']).ljust(18),
                      (f'  {count(moved, "file"):<12}', 'muted'), (word.ljust(16), role),
                      (f'  {clean(batch["id"][:8])}', 'faint'))
        if not batches:
            self.line('FluxSort has not moved anything in this folder.')
        self.line()


# ── One-shot commands ────────────────────────────────────────────────────────

NEEDS_YES = 'this needs a yes from you; run it in a terminal or pass --yes'


def ask(question: str) -> bool:
    return input(f'  {question} [y/N] ').strip().lower() in ('y', 'yes')


def need_terminal(assume_yes: bool) -> None:
    if not assume_yes and not sys.stdin.isatty():
        raise Failure(NEEDS_YES)


def quoted(path: Path) -> str:
    text = clean(path)
    return f'"{text}"' if ' ' in text else text


def scan(session: Session, printer: Printer, root: Path) -> dict:
    return printer.track('Checking files', lambda progress: session.scan(root, progress))


def cmd_scan(session, printer, root, args) -> int:
    plan = scan(session, printer, root)
    if args.json:
        print(json.dumps(plan))
        return 0
    printer.plan(plan, args.all)
    if ready(plan):
        printer.line(('Nothing has moved. To apply: ', 'muted'), f'fluxsort sort {quoted(root)}')
    return 0


def cmd_sort(session, printer, root, args) -> int:
    need_terminal(args.yes)
    plan = scan(session, printer, root)
    printer.plan(plan, args.all)
    moves = ready(plan)
    if not moves:
        return 0
    if not args.yes and not ask(f'Move {count(len(moves), "file")}?'):
        printer.line('Nothing moved.')
        return 0
    batch = apply(session, printer, plan)
    printer.applied(batch, f'fluxsort undo {quoted(root)}')
    return 130 if batch['status'] == 'cancelled' else 1 if batch['failed_moves'] else 0


def apply(session: Session, printer: Printer, plan: dict) -> dict:
    """Move files off the main thread so Ctrl+C stops between files, not inside one."""
    cancel, outcome = threading.Event(), {}

    def work(progress) -> None:
        try:
            outcome['batch'] = session.apply(plan, progress, cancel)
        except BaseException as error:
            outcome['error'] = error

    def drive(progress) -> None:
        worker = threading.Thread(target=work, args=(progress,))
        worker.start()
        while worker.is_alive():
            try:
                worker.join(0.1)  # Short waits keep Ctrl+C responsive on Windows.
            except KeyboardInterrupt:
                cancel.set()

    printer.track('Moving files', drive)
    if 'error' in outcome:
        raise outcome['error']
    return outcome['batch']


def cmd_history(session, printer, root, args) -> int:
    batches = session.history(root)
    if args.json:
        print(json.dumps(batches))
    else:
        printer.history(batches)
    return 0


def cmd_undo(session, printer, root, args) -> int:
    need_terminal(args.yes)
    batches = session.history(root)
    if args.batch:
        found = [batch for batch in batches if batch['id'].startswith(args.batch)]
        if len(found) != 1:
            raise Failure(f'{"several batches match" if found else "no batch matches"} {args.batch!r}; '
                          'see "fluxsort history"')
    else:
        found = [batch for batch in batches if batch_undoable(batch)][:1]
        if not found:
            printer.line('There is nothing to undo here.')
            return 0
    batch = found[0]
    preview = session.preview_undo(root, batch['id'])
    printer.line()
    printer.line((when(batch['created_at']), 'bold'), (f'  {count(len(preview["ready"]), "file")} can go back', 'muted'))
    for conflict in preview['conflicts'][:10]:
        printer.line((f'  {clean(Path(conflict["source"]).name)}  ', 'text'), (clean(conflict['error']), 'warn'))
    if not preview['ready']:
        printer.line('Nothing can be put back.')
        return 1 if preview['conflicts'] else 0
    if not args.yes and not ask(f'Put {count(len(preview["ready"]), "file")} back?'):
        printer.line('Nothing moved.')
        return 0
    result = session.undo(root, batch['id'])
    printer.undone(result)
    return 1 if result['failed_undos'] else 0


# ── Plain prompts ────────────────────────────────────────────────────────────

def run_plain(session: Session, printer: Printer, folder: Path | None) -> int:
    """The numbered menu, for pipes, screen readers and terminals without cursor control."""
    say = printer.line
    say()
    say(('FluxSort', 'bold accent'), ('  Nothing moves until you approve it.', 'muted'))

    def choose() -> Path:
        while True:
            say()
            say((f'Current folder: {short_path(Path.cwd())}', 'muted'))
            answer = input('  Press Enter to use it, or type another path: ').strip()
            try:
                return session.resolve(Path.cwd() if answer.lower() in ('', 'y', 'yes') else answer)
            except (OSError, ValueError, RuntimeError) as error:
                printer.problem(error)

    def load() -> dict:
        plan = scan(session, printer, root)
        say()
        say((short_path(root), 'bold'))
        say(f'Total files found: {len(plan["moves"])}', (f'  {size(weight(plan["moves"]))}', 'muted'))
        return plan

    def pause() -> None:
        input('  Press Enter to go back to the menu. ')

    def put_back(batch: dict) -> None:
        printer.undone(session.undo(root, batch['id']))

    try:
        root = folder or choose()
        plan = load()
        while True:
            say()
            for number, label in enumerate(('Preview the plan', 'Move files', 'Undo a past batch',
                                            'Change folder', 'Exit'), 1):
                say((f'{number}  ', 'accent'), label)
            choice = input('  Choose 1-5: ').strip()
            try:
                if choice == '1':
                    printer.plan(plan, everything=True)
                    pause()
                elif choice == '2':
                    printer.plan(plan)
                    moves = ready(plan)
                    if moves and ask(f'Move {count(len(moves), "file")}?'):
                        batch = apply(session, printer, plan)
                        printer.applied(batch, '')
                        if batch['successful_moves'] and ask('Undo this?'):
                            put_back(batch)
                        plan = load()
                    pause()
                elif choice == '3':
                    batches = [batch for batch in session.history(root) if batch_undoable(batch)]
                    printer.history(batches)
                    if batches:
                        number = input('  Number to undo, or 0 to go back: ').strip()
                        if number.isdecimal() and 1 <= int(number) <= len(batches):
                            put_back(batches[int(number) - 1])
                            plan = load()
                    pause()
                elif choice == '4':
                    root = choose()
                    plan = load()
                elif choice == '5':
                    return 0
                else:
                    printer.problem('enter a number from 1 to 5')
            except (OSError, ValueError, JournalError) as error:
                printer.problem(error)
    except EOFError:
        return 0


# ── Arguments ────────────────────────────────────────────────────────────────

def build_parser(command: str | None) -> argparse.ArgumentParser:
    about = {
        None: 'Sort a messy folder into tidy ones. See every move first, undo it after.',
        'scan': 'Show what would move and why. Changes nothing.',
        'sort': 'Show the plan, ask for a yes, then move the files.',
        'history': 'List the batches FluxSort has moved in a folder.',
        'undo': 'Put a batch of files back. Files changed since are left alone.',
    }[command]
    parser = argparse.ArgumentParser(prog='fluxsort' + (f' {command}' if command else ''), description=about,
                                     epilog=None if command else OVERVIEW,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('folder', nargs='?', metavar='FOLDER', help='folder to work on (default: current folder)')
    if command in (None, 'scan', 'sort'):
        parser.add_argument('-r', '--recursive', action=argparse.BooleanOptionalAction, default=None,
                            help='include files in subfolders')
        parser.add_argument('--hidden', action=argparse.BooleanOptionalAction, default=None,
                            help='include hidden files')
        parser.add_argument('--preset', choices=('simple', 'detailed'), help='how finely to split categories')
        parser.add_argument('--conflicts', choices=('rename', 'skip'), help='what to do when a name is taken')
    if command in ('scan', 'sort'):
        parser.add_argument('--all', action='store_true', help='list every file')
    if command in ('scan', 'history'):
        parser.add_argument('--json', action='store_true', help='print JSON for scripts')
    if command in ('sort', 'undo'):
        parser.add_argument('-y', '--yes', action='store_true', help='do not ask for confirmation')
    if command == 'undo':
        parser.add_argument('--batch', metavar='ID', help='batch to undo, from "fluxsort history"')
    if command is None:
        parser.add_argument('--plain', action='store_true', help='use simple prompts instead of the full screen')
        parser.add_argument('--version', action='version', version=f'fluxsort {__version__}')
    parser.add_argument('--ascii', action='store_true', help='draw with plain ASCII characters')
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        # A file name must never crash a legacy Windows code page.
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='replace')
    command = argv.pop(0) if argv and argv[0] in COMMANDS else None
    args = build_parser(command).parse_args(argv)
    session = Session(overrides={
        'recursive': getattr(args, 'recursive', None), 'include_hidden': getattr(args, 'hidden', None),
        'preset': getattr(args, 'preset', None), 'conflicts': getattr(args, 'conflicts', None)})
    printer = Printer(session, args.ascii)
    try:
        folder = session.resolve(args.folder) if args.folder else None
        if command:
            handler = {'scan': cmd_scan, 'sort': cmd_sort, 'history': cmd_history, 'undo': cmd_undo}[command]
            return handler(session, printer, folder or session.resolve(Path.cwd()), args)
        fullscreen = (sys.stdin.isatty() and sys.stdout.isatty() and not args.plain
                      and os.environ.get('TERM') != 'dumb')
        if not fullscreen:
            return run_plain(session, printer, folder)
        from .tui import run  # Loaded late so one-shot commands start quickly.
        return run(session, folder, args.ascii)
    except KeyboardInterrupt:
        printer.err.print()
        return 130
    except EOFError:
        # Windows calls its null device a terminal, so the question was asked.
        print()
        printer.problem(NEEDS_YES)
        return 2
    except (Failure, ScanCancelled, OSError, ValueError, RuntimeError) as error:
        printer.problem(error)
        return 2 if isinstance(error, Failure) else 1

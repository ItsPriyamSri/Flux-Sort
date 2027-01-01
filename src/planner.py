import copy
import os
import re
import stat
import threading
import unicodedata
import uuid
from pathlib import Path

from .classification import CATEGORIES, classify_file
from .file_scanner import ScanCancelled, ScanResult


SIMPLE_CATEGORIES = ['Documents', 'Images', 'Videos', 'Audio', 'Archives', 'Code', 'Other']
USER_CHOICE = 'You selected this category. '
_RESERVED = re.compile(r'^(CON|CONIN\$|CONOUT\$|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)', re.I)


def validate_folder(value: str) -> str:
    if (not value or len(value) > 100 or value in {'.', '..'}
            or value[-1] in ' .'
            or any(ord(c) < 32 or c in '/\\<>:"|?*' for c in value)
            or _RESERVED.match(value) or value.casefold().startswith('.fluxsort')):
        raise ValueError('Use a simple folder name without separators or reserved characters.')
    return value


def snapshot(path: Path) -> dict:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ValueError('Only regular files can be organized; links are not followed.')
    return dict(size=info.st_size, mtime_ns=info.st_mtime_ns, device=info.st_dev, inode=info.st_ino)


def canonical_root(directory: str) -> Path:
    root = Path(directory).expanduser()
    if not root.is_absolute():
        raise ValueError('Select an absolute folder path.')
    if not root.is_dir():
        raise ValueError('The selected folder does not exist or cannot be accessed.')
    root = root.resolve(strict=True)
    if root == Path(root.anchor):
        raise ValueError('Select a specific folder, not an entire filesystem root.')
    return root


def _key(path: Path) -> str:
    return unicodedata.normalize('NFC', str(path)).casefold()


def _summary(plan):
    moves = plan['moves']
    plan['summary'] = {'total': len(moves), **{action: sum(m['action'] == action for m in moves)
                                            for action in ('move', 'skip', 'review')},
                       'conflicts': sum(bool(m['conflict']) for m in moves)}


def _destinations(plan: dict):
    root = Path(plan['root'])
    occupied = set()
    folders, linked = set(), set()
    for move in plan['moves']:
        folder = root / validate_folder(move['category'])
        if folder not in folders:
            folders.add(folder)
            try:
                info = folder.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                linked.add(folder)
            elif stat.S_ISDIR(info.st_mode):
                occupied.update(_key(p) for p in folder.iterdir())
    for move in plan['moves']:
        source = Path(move['source'])
        folder = root / move['category']
        destination = folder / source.name
        move['conflict'] = None
        move['action'] = move['requested_action']
        if move['action'] == 'skip':
            move['conflict'] = None
        elif folder in linked:
            move['conflict'] = 'Destination folder is a link; it will not be followed.'
            move['action'] = 'review'
        elif folder.exists() and not folder.is_dir():
            move['conflict'] = 'A file already occupies the destination folder name.'
            move['action'] = 'review'
        elif source == destination:
            move['action'] = 'skip'
            move['conflict'] = 'Already organized in this folder.'
        elif move['action'] == 'move' and (_key(destination) in occupied or os.path.lexists(destination)):
            if plan['conflicts'] == 'skip':
                move['action'] = 'skip'
                move['conflict'] = 'Destination exists; left in place.'
            else:
                counter = 1
                while _key(destination) in occupied or os.path.lexists(destination):
                    destination = folder / f'{source.stem} ({counter}){source.suffix}'
                    counter += 1
                move['conflict'] = f'Renamed to {destination.name} to keep both files.'
        move['destination'] = str(destination)
        if move['action'] == 'move':
            occupied.add(_key(destination))
    _summary(plan)


def build_plan(scan: ScanResult, preset='simple', rules=None, conflicts='rename',
               progress=None, cancel_event: threading.Event | None = None) -> dict:
    if cancel_event is not None and cancel_event.is_set():
        raise ScanCancelled('Scan cancelled; no files were changed.')
    categories = list(SIMPLE_CATEGORIES if preset == 'simple' else CATEGORIES)
    categories.extend(r['category'] for r in rules or [] if r['category'] not in categories)
    plan = dict(id=str(uuid.uuid4()), revision=1, root=str(scan.scanned_path.resolve()),
                preset=preset, conflicts=conflicts, categories=list(dict.fromkeys(categories)),
                moves=[], errors=list(scan.errors))
    files = sorted((f for group in scan.files_by_category.values() for f in group),
                   key=lambda f: str(f.path).casefold())
    for index, file in enumerate(files):
        if cancel_event is not None and cancel_event.is_set():
            raise ScanCancelled('Scan cancelled; no files were changed.')
        try:
            before = snapshot(file.path)
            decision = classify_file(file.path, preset, rules)
            if snapshot(file.path) != before:
                raise ValueError('File changed during analysis; scan again.')
            action = 'review' if decision.pop('review_required') else 'move'
            plan['moves'].append(dict(id=str(uuid.uuid4()), source=str(file.path),
                                      destination='', action=action, requested_action=action,
                                      snapshot=before, change_ns=file.path.stat().st_ctime_ns,
                                      conflict=None, **decision))
        except (OSError, ValueError) as exc:
            plan['errors'].append(f'{file.name}: {exc}')
        if progress:
            progress(index + 1, len(files))
    _destinations(plan)
    return plan


def revise_plan(plan: dict, revision: int, changes: list[dict]) -> dict:
    if revision != plan['revision']:
        raise ValueError('This preview has changed. Reload it before applying your changes.')
    updated = copy.deepcopy(plan)
    by_id = {move['id']: move for move in updated['moves']}
    for change in changes:
        if change['id'] not in by_id:
            raise ValueError('The selected file is not in this preview.')
        move = by_id[change['id']]
        if change.get('category') is not None:
            move['category'] = validate_folder(change['category'])
            if move['category'] not in updated['categories']:
                updated['categories'].append(move['category'])
        move['requested_action'] = change['action']
        if (change['action'] == 'move' and change.get('category') is not None
                and not move['reason'].startswith(USER_CHOICE)):
            move['reason'] = USER_CHOICE + move['reason']
    _destinations(updated)
    updated['revision'] += 1
    return updated


def verify_unchanged(moves: list[dict], cancel_event: threading.Event | None = None) -> None:
    """Refuse to apply a preview whose files were edited since it was built.

    Missing files and changed snapshots are left to the operation store, which
    reports them per item; this catches edits that preserve size and mtime.
    """
    for move in moves:
        if cancel_event is not None and cancel_event.is_set():
            raise ScanCancelled('Apply cancelled before any moves.')
        path = Path(move['source'])
        try:
            if snapshot(path) != move['snapshot']:
                continue
            evidence = classify_file(path)['evidence']
            changed = (path.stat().st_ctime_ns != move['change_ns'] or
                       evidence.get('header_sha256') != move['evidence'].get('header_sha256'))
        except (OSError, ValueError):
            continue
        if changed:
            raise ValueError(f'{path.name} changed since the preview. Scan again before applying.')

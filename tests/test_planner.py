import threading
from pathlib import Path

import pytest

from src.file_scanner import FileScanner, ScanCancelled
from src.planner import build_plan, canonical_root, revise_plan, validate_folder


def scan(root, **kwargs):
    return FileScanner().scan_directory(root, max_depth=0, **kwargs)


def test_explainable_plan_leaves_unknown_for_review(tmp_path):
    (tmp_path / 'notes.txt').write_text('notes')
    (tmp_path / 'mystery.blob').write_bytes(b'???')
    plan = build_plan(scan(tmp_path))
    assert plan['summary'] == dict(total=2, move=1, review=1, skip=0, conflicts=0)
    assert all(m['reason'] and m['snapshot'] and m['evidence'] for m in plan['moves'])
    assert (tmp_path / 'notes.txt').exists()
    assert not (tmp_path / 'Documents').exists()


def test_exact_collision_and_review_revision(tmp_path):
    (tmp_path / 'notes.txt').write_text('new')
    (tmp_path / 'Documents').mkdir()
    (tmp_path / 'Documents' / 'notes.txt').write_text('old')
    plan = build_plan(scan(tmp_path))
    move = plan['moves'][0]
    assert Path(move['destination']).name == 'notes (1).txt'
    assert move['conflict']
    revised = revise_plan(plan, 1, [dict(id=move['id'], action='move', category='Work')])
    assert revised['revision'] == 2
    assert Path(revised['moves'][0]['destination']).parent.name == 'Work'
    assert plan['revision'] == 1
    with pytest.raises(ValueError):
        revise_plan(revised, 1, [])


def test_collision_skip(tmp_path):
    (tmp_path / 'a.txt').touch()
    (tmp_path / 'Documents').mkdir()
    (tmp_path / 'Documents' / 'a.txt').touch()
    plan = build_plan(scan(tmp_path), conflicts='skip')
    assert plan['moves'][0]['action'] == 'skip'


def test_reserved_files_and_links_excluded_even_when_hidden(tmp_path):
    (tmp_path / '.fluxsort_history.json').write_text('{}')
    (tmp_path / 'a.txt').touch()
    try:
        (tmp_path / 'link.txt').symlink_to(tmp_path / 'a.txt')
    except OSError:
        pytest.skip('Symlink privilege unavailable')
    result = scan(tmp_path, include_hidden=True)
    assert result.total_files == 1
    assert any('Skipped link' in error for error in result.errors)


def test_cancel_before_walk(tmp_path):
    (tmp_path / 'a.txt').touch()
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ScanCancelled):
        scan(tmp_path, cancel_event=cancel)


def test_internal_collision_and_already_organized(tmp_path):
    for folder in ['One', 'Two', 'Documents']:
        (tmp_path / folder).mkdir()
        (tmp_path / folder / 'a.txt').touch()
    plan = build_plan(FileScanner().scan_directory(tmp_path))
    destinations = [m['destination'] for m in plan['moves'] if m['action'] == 'move']
    assert len(destinations) == len(set(destinations)) == 2
    assert plan['summary']['skip'] == 1


@pytest.mark.parametrize('name', ['../escape', '/tmp', 'a/b', 'a\\b', 'CON', 'NUL.txt', '.', '..', 'ends.', 'ends ', 'bad:folder', '.fluxsort-data'])
def test_invalid_folder_names(name):
    with pytest.raises(ValueError):
        validate_folder(name)


def test_root_validation(tmp_path):
    assert canonical_root(str(tmp_path)) == tmp_path.resolve()
    with pytest.raises(ValueError):
        canonical_root(str(tmp_path / 'absent'))
    with pytest.raises(ValueError):
        canonical_root(tmp_path.anchor)


def test_destination_symlink_is_review(tmp_path):
    (tmp_path / 'a.txt').touch()
    (tmp_path / 'elsewhere').mkdir()
    try:
        (tmp_path / 'Documents').symlink_to(tmp_path / 'elsewhere', target_is_directory=True)
    except OSError:
        pytest.skip('Symlink privilege unavailable')
    plan = build_plan(scan(tmp_path))
    assert plan['summary']['review'] == 1
    revised = revise_plan(plan, 1, [dict(id=plan['moves'][0]['id'], action='skip')])
    assert revised['summary']['review'] == 0
    assert revised['summary']['skip'] == 1


def test_reparse_directories_are_not_scanned_or_listed(tmp_path, monkeypatch):
    from types import SimpleNamespace

    (tmp_path / 'a.txt').write_text('notes')
    folder = tmp_path / 'Documents'
    folder.mkdir()
    (folder / 'outside.txt').write_text('must not be inspected')
    original_stat = Path.lstat
    original_iter = Path.iterdir

    def reparse_stat(path, *args, **kwargs):
        info = original_stat(path, *args, **kwargs)
        if path == folder:
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
        return info

    def guarded_iter(path):
        assert path != folder, 'Reparse directory was followed'
        return original_iter(path)

    monkeypatch.setattr(Path, 'lstat', reparse_stat)
    monkeypatch.setattr(Path, 'iterdir', guarded_iter)
    result = FileScanner().scan_directory(tmp_path)
    assert result.total_files == 1
    plan = build_plan(result)
    assert plan['summary']['review'] == 1


def test_new_category_must_be_safe(tmp_path):
    (tmp_path / 'a.txt').touch()
    plan = build_plan(scan(tmp_path))
    with pytest.raises(ValueError):
        revise_plan(plan, 1, [dict(id=plan['moves'][0]['id'], action='move', category='../escape')])

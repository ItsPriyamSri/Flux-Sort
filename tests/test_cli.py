import io
import json
import os
from pathlib import Path
import subprocess
import sys

from src import cli


def test_cli_scan_and_exit_preserves_files(tmp_path):
    file = tmp_path / 'notes.txt'
    file.write_text('leave this file in place')
    result = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'flux_sort.py')],
                            input=f'{tmp_path}\n5\n', capture_output=True, text=True, encoding='utf-8',
                            env={**os.environ, 'PYTHONIOENCODING': 'utf-8'}, timeout=15)
    assert result.returncode == 0
    assert 'Total files found: 1' in result.stdout
    assert 'Unexpected error' not in result.stdout
    assert file.read_text() == 'leave this file in place'


def test_cli_rejects_changed_scan_snapshot(tmp_path):
    from src.file_scanner import FileScanner
    from src.file_sorter import FileSorter

    file = tmp_path / 'notes.txt'
    file.write_text('original')
    scan = FileScanner().scan_directory(tmp_path)
    file.write_text('changed after scanning')
    result = FileSorter(tmp_path).sort_files(scan, dry_run=False)
    assert result.successful_moves == 0
    assert result.failed_moves == 1
    assert 'changed since scan' in result.errors[0]
    assert file.read_text() == 'changed after scanning'


SCRIPT = str(Path(__file__).resolve().parents[1] / 'flux_sort.py')


def fluxsort(tmp_path, *args, **kwargs):
    env = {**os.environ, 'PYTHONIOENCODING': kwargs.pop('encoding', 'utf-8'),
           'FLUXSORT_CONFIG_DIR': str(tmp_path / 'config')}
    return subprocess.run([sys.executable, SCRIPT, *map(str, args)], capture_output=True, text=True,
                          encoding='utf-8', errors='replace', env=env, timeout=30, **kwargs)


def inbox(tmp_path):
    root = tmp_path / 'in box'
    root.mkdir()
    (root / 'notes.txt').write_text('hello')
    (root / 'tool.py').write_text('print()')
    (root / 'mystery.qqq').write_text('???')
    return root


def test_scan_reports_without_touching_the_folder(tmp_path):
    root = inbox(tmp_path)
    result = fluxsort(tmp_path, 'scan', root, '--json')
    plan = json.loads(result.stdout)
    assert result.returncode == 0
    assert plan['summary']['move'] == 2 and plan['summary']['review'] == 1
    assert sorted(path.name for path in root.iterdir()) == ['mystery.qqq', 'notes.txt', 'tool.py']


def test_sort_history_and_undo_round_trip(tmp_path):
    root = inbox(tmp_path)
    assert fluxsort(tmp_path, 'sort', root, '--yes').returncode == 0
    assert (root / 'Documents' / 'notes.txt').is_file()
    assert (root / 'mystery.qqq').is_file()
    batches = json.loads(fluxsort(tmp_path, 'history', root, '--json').stdout)
    assert len(batches) == 1
    assert fluxsort(tmp_path, 'undo', root, '--yes', '--batch', batches[0]['id'][:8]).returncode == 0
    assert (root / 'notes.txt').is_file() and (root / 'tool.py').is_file()
    assert 'nothing to undo' in fluxsort(tmp_path, 'undo', root, '--yes').stdout


def test_sort_refuses_to_move_without_a_yes(tmp_path):
    root = inbox(tmp_path)
    result = fluxsort(tmp_path, 'sort', root, stdin=subprocess.DEVNULL)
    assert result.returncode == 2 and '--yes' in result.stderr
    assert (root / 'notes.txt').is_file()


def test_sort_explains_a_question_nobody_can_answer(tmp_path, monkeypatch, capsys):
    # What Windows does when a scheduled job has no input.
    class Null(io.StringIO):
        def isatty(self):
            return True

    root = inbox(tmp_path)
    monkeypatch.setenv('FLUXSORT_CONFIG_DIR', str(tmp_path / 'config'))
    monkeypatch.setattr('sys.stdin', Null())
    assert cli.main(['sort', str(root)]) == 2
    assert '--yes' in capsys.readouterr().err
    assert (root / 'notes.txt').is_file()


def test_plain_menu_moves_and_undoes(tmp_path):
    root = inbox(tmp_path)
    result = fluxsort(tmp_path, '--plain', input=f'{root}\n2\nyes\nno\n\n5\n')
    assert result.returncode == 0, result.stderr
    assert (root / 'Documents' / 'notes.txt').is_file()
    result = fluxsort(tmp_path, '--plain', root, input='3\n1\n\n5\n')
    assert result.returncode == 0, result.stderr
    assert (root / 'notes.txt').is_file()


def test_output_survives_a_legacy_code_page(tmp_path):
    root = inbox(tmp_path)
    (root / 'r\u00e9sum\u00e9 \u6587.pdf').write_bytes(b'%PDF-1.7')
    result = fluxsort(tmp_path, 'scan', root, '--all', encoding='cp1252')
    assert result.returncode == 0, result.stderr
    assert '# Documents' in result.stdout


def test_missing_folder_is_one_clear_line(tmp_path):
    result = fluxsort(tmp_path, 'scan', tmp_path / 'nope')
    assert result.returncode == 1
    assert result.stderr.count('\n') == 1 and 'Traceback' not in result.stderr


def test_file_names_cannot_drive_the_terminal():
    from src.terminal import clean
    assert clean('a\x1b[2Jb\u202egpj.exe\udcff') == 'a\ufffd[2Jb\ufffdgpj.exe?'


def test_flow_keeps_small_categories_visible_and_fills_the_width():
    from src.terminal import ASCII, PALETTES, flow
    strip = flow([('Images', 9999), ('Code', 1)], 20, PALETTES['copper'], ASCII)
    assert strip.plain == '#' * 20
    assert len({span.style for span in strip.spans}) >= 2

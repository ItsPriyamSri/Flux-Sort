import os
from pathlib import Path
import subprocess
import sys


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

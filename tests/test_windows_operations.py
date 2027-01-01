"""Native Windows integration tests; never substitute mocked POSIX operations."""

import ctypes
import json
import multiprocessing
import os
import subprocess
from pathlib import Path

import pytest

from src.file_detector import FileCategory, FileInfo
from src.file_scanner import ScanResult
from src.file_sorter import FileSorter
from src.operation_store import JournalError, snapshot
from src import windows_operations as win


pytestmark = pytest.mark.skipif(os.name != "nt", reason="requires real Win32 filesystem handles")


def make_move(root, name="a.txt", destination="Documents/a.txt"):
    source = root / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"original content")
    return dict(id=name, source=str(source), destination=str(root / destination),
                category="Documents", snapshot=snapshot(source.stat()))


def symlink_or_skip(link, target, directory=False):
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError as exc:
        if exc.winerror in {1, 50, 1314}:
            pytest.skip("filesystem or account does not support symlink creation")
        raise


def hardlink_or_skip(link, target):
    try:
        os.link(target, link)
    except OSError as exc:
        if exc.winerror in {1, 50}:
            pytest.skip("filesystem does not support hard links")
        raise


def test_real_apply_undo_identity_and_persisted_journal(tmp_path):
    move = make_move(tmp_path, "incoming/résumé-\U0001d11e.txt", "Documents/résumé-\U0001d11e.txt")
    sorter = FileSorter(tmp_path)
    assert isinstance(sorter._store, win.WindowsOperationStore)
    batch = sorter.execute_moves([move], "batch")
    assert batch["status"] == "completed", batch["errors"]
    source, destination = Path(move["source"]), Path(move["destination"])
    assert not source.exists()
    assert destination.read_bytes() == b"original content"
    assert snapshot(destination.stat()) == move["snapshot"]
    journal = json.loads((tmp_path / win.WindowsOperationStore.JOURNAL).read_text())
    assert journal["batches"][0]["moves"][0]["status"] == "completed"
    assert journal["batches"][0]["moves"][0]["fingerprint"]["snapshot"] == move["snapshot"]
    assert len(FileSorter(tmp_path).preview_undo("batch")["ready"]) == 1
    undone = FileSorter(tmp_path).undo_batch("batch")
    assert undone["undo_status"] == "undone", undone["undo_errors"]
    assert snapshot(source.stat()) == move["snapshot"]
    assert not destination.exists()
    assert source.parent.is_dir() and destination.parent.is_dir()


def test_planning_uses_native_root_context_and_dry_run_is_read_only(tmp_path):
    move = make_move(tmp_path)
    path = Path(move["source"])
    info = FileInfo(path, path.name, path.suffix, move["snapshot"]["size"], FileCategory.DOCUMENTS)
    scan = ScanResult(tmp_path, 1, info.size, {FileCategory.DOCUMENTS: [info]}, 0, 0, [])
    sorter = FileSorter(tmp_path)
    assert sorter.sort_files(scan).successful_moves == 1
    assert list(tmp_path.iterdir()) == [path]
    result = sorter.sort_files(scan, dry_run=False)
    assert result.successful_moves == 1, result.errors


def test_handle_snapshot_matches_pathlib_and_hash_is_chunked(tmp_path, monkeypatch):
    source = tmp_path / "large.bin"
    source.write_bytes(b"z" * (win._CHUNK * 2 + 3))
    read = os.read
    lengths = []

    def bounded_read(fd, length):
        lengths.append(length)
        assert length <= win._CHUNK
        return read(fd, length)

    monkeypatch.setattr(os, "read", bounded_read)
    store = win.WindowsOperationStore(tmp_path)
    with store.opened_root() as root:
        assert store.inspect(root, source) == snapshot(source.stat())
        fp = store.fingerprint(root, source, snapshot(source.stat()))
    assert len(lengths) >= 4
    assert fp["snapshot"] == snapshot(source.stat())


def test_apply_and_undo_idempotency_survive_new_instances(tmp_path):
    move = make_move(tmp_path)
    applied = FileSorter(tmp_path).execute_moves([move], "batch", "apply-key")
    assert applied["successful_moves"] == 1
    assert FileSorter(tmp_path).execute_moves([move], idempotency_key="apply-key") == applied
    undone = FileSorter(tmp_path).undo_batch("batch", "undo-key")
    assert undone["successful_undos"] == 1
    Path(move["destination"]).write_text("unrelated")
    assert FileSorter(tmp_path).undo_batch("batch", "undo-key") == undone
    assert Path(move["destination"]).read_text() == "unrelated"
    with pytest.raises(ValueError, match="different moves"):
        FileSorter(tmp_path).execute_moves([], idempotency_key="apply-key")


@pytest.mark.parametrize("replacement", [False, True])
def test_stale_files_rejected_including_same_bytes_new_identity(tmp_path, replacement):
    move = make_move(tmp_path)
    source = Path(move["source"])
    old = source.stat()
    if replacement:
        source.rename(tmp_path / "old.txt")
        source.write_bytes(b"original content")
        os.utime(source, ns=(old.st_atime_ns, old.st_mtime_ns))
    else:
        source.write_bytes(b"changed since scan")
    batch = FileSorter(tmp_path).execute_moves([move])
    assert batch["failed_moves"] == 1
    assert source.exists() and not Path(move["destination"]).exists()


def test_undo_changed_content_and_occupied_source_are_conflicts(tmp_path):
    move = make_move(tmp_path)
    sorter = FileSorter(tmp_path)
    assert sorter.execute_moves([move], "batch")["successful_moves"] == 1
    source, destination = Path(move["source"]), Path(move["destination"])
    source.write_text("new occupant")
    assert sorter.undo_batch("batch")["failed_undos"] == 1
    assert source.read_text() == "new occupant"
    source.unlink()
    old = destination.stat()
    destination.write_bytes(b"x" * old.st_size)
    os.utime(destination, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert sorter.preview_undo("batch")["ready"] == []
    assert sorter.undo_batch("batch")["failed_undos"] == 1
    assert not source.exists()


@pytest.mark.parametrize("race", [False, True])
def test_destination_collision_never_overwrites(tmp_path, monkeypatch, race):
    move = make_move(tmp_path)
    destination = Path(move["destination"])
    if race:
        rename = win._rename

        def racing_rename(handle, parent, name):
            destination.write_text("race winner")
            return rename(handle, parent, name)

        monkeypatch.setattr(win, "_rename", racing_rename)
    else:
        destination.parent.mkdir()
        destination.write_text("race winner")
    batch = FileSorter(tmp_path).execute_moves([move])
    assert batch["successful_moves"] == 0
    assert destination.read_text() == "race winner"
    assert Path(move["source"]).read_bytes() == b"original content"


def test_native_cross_volume_failure_has_no_copy_fallback(tmp_path, monkeypatch):
    move = make_move(tmp_path)

    def cross_volume(*args):
        raise ctypes.WinError(17)  # ERROR_NOT_SAME_DEVICE

    monkeypatch.setattr(win, "_rename", cross_volume)
    batch = FileSorter(tmp_path).execute_moves([move])
    assert batch["failed_moves"] == 1
    assert Path(move["source"]).exists()
    assert not Path(move["destination"]).exists()


def test_pinned_ancestors_and_source_cannot_be_replaced(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    move = make_move(root, "incoming/a.txt")
    rename = win._rename
    observed = []

    def checked_rename(handle, parent, name):
        for path in (root, root / "incoming", Path(move["source"]), parent.path):
            with pytest.raises(OSError):
                path.rename(path.with_name(path.name + "-replaced"))
        with pytest.raises(OSError):
            Path(move["source"]).write_bytes(b"malicious write")
        observed.append(True)
        return rename(handle, parent, name)

    monkeypatch.setattr(win, "_rename", checked_rename)
    batch = FileSorter(root).execute_moves([move])
    assert batch["successful_moves"] == 1, batch["errors"]
    assert observed == [True]


@pytest.mark.parametrize("kind", ["source", "destination", "source_parent", "destination_parent", "root"])
def test_symlink_paths_rejected(tmp_path, kind):
    root = tmp_path / "root"
    root.mkdir()
    move = make_move(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.txt").write_text("outside")
    if kind == "source":
        Path(move["source"]).unlink()
        symlink_or_skip(Path(move["source"]), outside / "a.txt")
    elif kind == "destination":
        Path(move["destination"]).parent.mkdir()
        symlink_or_skip(Path(move["destination"]), outside / "a.txt")
    elif kind == "source_parent":
        symlink_or_skip(root / "alias", outside, True)
        move["source"] = str(root / "alias/a.txt")
    elif kind == "destination_parent":
        symlink_or_skip(root / "Documents", outside, True)
    else:
        alias = tmp_path / "alias"
        symlink_or_skip(alias, root, True)
        with pytest.raises(OSError):
            FileSorter(alias).execute_moves([move])
        return
    assert FileSorter(root).execute_moves([move])["successful_moves"] == 0
    assert (outside / "a.txt").read_text() == "outside"


@pytest.mark.parametrize("kind", ["root", "source_parent", "destination_parent"])
def test_junctions_rejected(tmp_path, kind):
    root = tmp_path / "root"
    root.mkdir()
    move = make_move(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.txt").write_text("outside")
    junction = tmp_path / "alias" if kind == "root" else root / ("alias" if kind == "source_parent" else "Documents")
    target = root if kind == "root" else outside
    result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(target)],
                            capture_output=True, text=True)
    if result.returncode:
        pytest.skip("junction creation unavailable: " + result.stderr)
    try:
        if kind == "root":
            with pytest.raises(OSError):
                FileSorter(junction).execute_moves([move])
        else:
            if kind == "source_parent":
                move["source"] = str(junction / "a.txt")
            assert FileSorter(root).execute_moves([move])["successful_moves"] == 0
        assert (outside / "a.txt").read_text() == "outside"
    finally:
        os.rmdir(junction)  # Remove junction only, never its target tree.


@pytest.mark.parametrize("name", [win.WindowsOperationStore.LOCK, win.WindowsOperationStore.JOURNAL,
                                 win.WindowsOperationStore.LEGACY])
@pytest.mark.parametrize("kind", ["directory", "hardlink", "symlink"])
def test_special_metadata_fails_closed(tmp_path, name, kind):
    move = make_move(tmp_path)
    metadata = tmp_path / name
    target = tmp_path / "precious"
    target.write_text("do not touch")
    if kind == "directory":
        metadata.mkdir()
    elif kind == "hardlink":
        hardlink_or_skip(metadata, target)
    else:
        symlink_or_skip(metadata, target)
    with pytest.raises(JournalError):
        FileSorter(tmp_path).execute_moves([move])
    assert target.read_text() == "do not touch"
    assert Path(move["source"]).exists()
    assert not Path(move["destination"]).exists()


@pytest.mark.parametrize("name", [".FLUXSORT_OPERATIONS.JSON", "a.txt:stream", "NUL.txt", "COM1",
                                 "trailing.", "trailing ", "FLUXSO~1.JSO", "x/../a.txt"])
def test_windows_path_aliases_and_metadata_names_rejected(tmp_path, name):
    move = make_move(tmp_path)
    move["destination"] = str(tmp_path / name)
    assert FileSorter(tmp_path).execute_moves([move])["failed_moves"] == 1
    assert Path(move["source"]).exists()


@pytest.mark.parametrize("contents", ["{broken", "null", '{"version":1,"version":1}'])
def test_corrupt_journal_is_preserved(tmp_path, contents):
    move = make_move(tmp_path)
    journal = tmp_path / win.WindowsOperationStore.JOURNAL
    journal.write_text(contents)
    with pytest.raises(JournalError):
        FileSorter(tmp_path).execute_moves([move])
    assert journal.read_text() == contents
    assert Path(move["source"]).exists()


def test_legacy_metadata_preserved_and_undo_refused(tmp_path):
    move = make_move(tmp_path)
    destination = Path(move["destination"])
    destination.parent.mkdir()
    Path(move["source"]).rename(destination)
    legacy = tmp_path / win.WindowsOperationStore.LEGACY
    legacy.write_text(json.dumps([dict(source_path=move["source"], destination_path=move["destination"],
        category="Documents", operation_id="legacy", timestamp="2025-01-01T00:00:00")]))
    previous = legacy.read_bytes()
    sorter = FileSorter(tmp_path)
    assert sorter.list_batches()[0]["status"] == "legacy"
    assert sorter.undo_batch("legacy")["failed_undos"] == 1
    assert legacy.read_bytes() == previous
    assert destination.exists()


@pytest.mark.parametrize("failure", ["fsync", "publish"])
def test_journal_publication_failure_prevents_mutation(tmp_path, monkeypatch, failure):
    move = make_move(tmp_path)
    FileSorter(tmp_path).execute_moves([], "previous")
    journal = tmp_path / win.WindowsOperationStore.JOURNAL
    previous = journal.read_bytes()

    def fail(*args, **kwargs):
        raise OSError("injected persistence failure")

    if failure == "fsync":
        monkeypatch.setattr(os, "fsync", fail)
    else:
        monkeypatch.setattr(win, "_publish", fail)
    with pytest.raises(JournalError):
        FileSorter(tmp_path).execute_moves([move])
    assert journal.read_bytes() == previous
    assert Path(move["source"]).exists()
    assert not Path(move["destination"]).parent.exists()


def test_durable_intents_precede_mkdir_and_native_rename(tmp_path, monkeypatch):
    move = make_move(tmp_path, destination="Documents/nested/a.txt")
    mkdir, rename = os.mkdir, win._rename
    observed = []

    def stage():
        # The newest log line, read while the batch still holds the file open.
        line = (tmp_path / win.WindowsOperationStore.LOG).read_text().splitlines()[-1]
        return json.loads(line.split(" ", 1)[1])[-1][1]["status"]

    def checked_mkdir(*args, **kwargs):
        observed.append(stage())
        assert stage() == "directory_intent"
        return mkdir(*args, **kwargs)

    def checked_rename(*args):
        observed.append(stage())
        assert stage() == "unlink_intent"
        return rename(*args)

    monkeypatch.setattr(os, "mkdir", checked_mkdir)
    monkeypatch.setattr(win, "_rename", checked_rename)
    assert FileSorter(tmp_path).execute_moves([move])["successful_moves"] == 1
    assert observed == ["directory_intent", "directory_intent", "unlink_intent"]


@pytest.mark.parametrize("undo", [False, True])
def test_recovery_after_native_rename_before_completion_save(tmp_path, monkeypatch, undo):
    move = make_move(tmp_path)
    if undo:
        assert FileSorter(tmp_path).execute_moves([move], "batch")["successful_moves"] == 1
    save = win.WindowsOperationStore.save
    key, terminal = ("undo_status", "undone") if undo else ("status", "completed")

    def fail_completion(self, root, data):
        if data["batches"][0]["moves"][0].get(key) == terminal:
            raise JournalError("crash after rename")
        return save(self, root, data)

    monkeypatch.setattr(win.WindowsOperationStore, "save", fail_completion)
    with pytest.raises(JournalError):
        if undo:
            FileSorter(tmp_path).undo_batch("batch")
        else:
            FileSorter(tmp_path).execute_moves([move], "batch")
    monkeypatch.setattr(win.WindowsOperationStore, "save", save)
    recovered = FileSorter(tmp_path).list_batches()[0]
    assert recovered["moves"][0][key] == terminal
    assert (Path(move["source"]) if undo else Path(move["destination"])).exists()


def _lock_worker(root, connection):
    connection.send("waiting")
    connection.send(len(FileSorter(root).list_batches()))
    connection.close()


def test_os_lock_serializes_processes_without_deleting_lock(tmp_path):
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    store = win.WindowsOperationStore(tmp_path)
    process = context.Process(target=_lock_worker, args=(tmp_path, child))
    try:
        with store.locked():
            before = (tmp_path / store.LOCK).stat().st_ino
            process.start()
            assert parent.poll(15) and parent.recv() == "waiting"
            assert not parent.poll(0.2)
        assert parent.poll(15) and parent.recv() == 0
        process.join(15)
        assert process.exitcode == 0
        assert (tmp_path / store.LOCK).stat().st_ino == before
    finally:
        if process.is_alive():
            process.terminate()
            process.join(15)
        parent.close()
        child.close()


@pytest.mark.parametrize("which", ["source", "destination"])
def test_directory_leaf_is_not_a_file(tmp_path, which):
    move = make_move(tmp_path)
    path = Path(move[which])
    if which == "source":
        path.unlink()
    path.mkdir(parents=True)
    assert FileSorter(tmp_path).execute_moves([move])["failed_moves"] == 1
    assert path.is_dir()


def test_existing_writer_causes_safe_sharing_failure(tmp_path):
    move = make_move(tmp_path)
    with open(move["source"], "r+b") as writer:
        writer.write(b"original content")
        writer.flush()
        # Even an otherwise valid snapshot is unsafe while this writer is open.
        move["snapshot"] = snapshot(Path(move["source"]).stat())
        assert FileSorter(tmp_path).execute_moves([move])["failed_moves"] == 1
    assert Path(move["source"]).exists()
    assert not Path(move["destination"]).exists()


def _crash_worker(root, move, after_rename):
    if after_rename:
        rename = win._rename

        def crash(*args):
            rename(*args)
            os._exit(31)

        win._rename = crash
    else:
        record = win.WindowsOperationStore.record

        def crash(self, handle, data, move, **kwargs):
            record(self, handle, data, move, **kwargs)
            if move["status"] == "unlink_intent":
                os._exit(31)

        win.WindowsOperationStore.record = crash
    FileSorter(root).execute_moves([move], "crashed")


@pytest.mark.parametrize("after_rename", [False, True])
def test_process_death_releases_lock_and_recovers_conservatively(tmp_path, after_rename):
    move = make_move(tmp_path)
    process = multiprocessing.get_context("spawn").Process(
        target=_crash_worker, args=(tmp_path, move, after_rename))
    try:
        process.start()
        process.join(15)
        assert process.exitcode == 31
        batch = FileSorter(tmp_path).list_batches()[0]
        assert batch["status"] == ("completed" if after_rename else "recovery_required")
        assert Path(move["destination"] if after_rename else move["source"]).exists()
        if after_rename:
            assert FileSorter(tmp_path).undo_batch("crashed")["successful_undos"] == 1
    finally:
        if process.is_alive():
            process.terminate()
            process.join(15)

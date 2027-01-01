"""Safety regression tests: real temporary files and fault-injected journals."""

import errno
import json
import multiprocessing
import os
import threading
import zlib
from pathlib import Path

import pytest

from src.file_detector import FileCategory, FileInfo
from src.file_scanner import ScanResult
from src.file_sorter import FileSorter, SortOperation
from src.operation_store import JournalError, OperationStore, snapshot


requires_posix_links = pytest.mark.skipif(
    os.name == "nt", reason="Requires POSIX hard-link/unlink stages")

requires_posix_replace = pytest.mark.skipif(
    os.name == "nt",
    reason="Windows publishes the journal via SetFileInformationByHandle, not os.replace")


def symlink_or_skip(link, target, target_is_directory=False):
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) in {1, 50, 1314}:
            pytest.skip("Filesystem or account does not support symlink creation")
        raise


def make_move(root, name="a.txt", destination="Documents/a.txt", category="Documents"):
    source = root / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("original content")
    return dict(id=name, source=str(source), destination=str(root / destination),
                category=category, snapshot=snapshot(source.stat()))


def scan(root, moves):
    categories = {}
    for move in moves:
        category = move["category"]
        try:
            category = FileCategory(category)
        except ValueError:
            pass
        source = Path(move["source"])
        categories.setdefault(category, []).append(FileInfo(
            source, source.name, source.suffix, move["snapshot"]["size"], category))
    return ScanResult(root, len(moves), sum(m["snapshot"]["size"] for m in moves),
                      categories, 0, 0, [])


def test_apply_undo_and_enum_history(tmp_path):
    move = make_move(tmp_path)
    sorter = FileSorter(tmp_path)
    batch = sorter.execute_moves([move], operation_id="one")
    assert batch["id"] == batch["operation_id"] == "one"
    assert batch["root"] == str(tmp_path)
    assert batch["status"] == "completed"
    assert batch["successful_moves"] == 1
    assert not Path(move["source"]).exists()
    assert sorter.get_operation_history()[0].category is FileCategory.DOCUMENTS
    assert len(sorter.preview_undo("one")["ready"]) == 1
    undone = FileSorter(tmp_path).undo_batch("one")
    assert undone["undo_status"] == "undone"
    assert undone["successful_undos"] == 1
    assert Path(move["source"]).read_text() == "original content"
    assert (tmp_path / "Documents").is_dir()  # Never clean unrelated directories.
    assert not Path(move["destination"]).exists()


def test_rename_preview_matches_apply_and_reserves_names(tmp_path):
    a = make_move(tmp_path, "one/a.txt")
    b = make_move(tmp_path, "two/a.txt")
    (tmp_path / "Documents").mkdir()
    (tmp_path / "Documents/a.txt").write_text("existing")
    sorter = FileSorter(tmp_path)
    scanned = scan(tmp_path, [a, b])
    preview = sorter.preview_sort_operation(scanned)[FileCategory.DOCUMENTS]
    assert [p.name for _, p in preview] == ["a (1).txt", "a (2).txt"]
    assert not (tmp_path / OperationStore.JOURNAL).exists()
    result = sorter.sort_files(scanned, dry_run=False)
    assert result.successful_moves == 2
    assert [op.destination_path for op in result.operations] == [p for _, p in preview]
    assert (tmp_path / "Documents/a.txt").read_text() == "existing"


def test_skip_and_overwrite_are_safe(tmp_path):
    move = make_move(tmp_path)
    destination = Path(move["destination"])
    destination.parent.mkdir()
    destination.write_text("keep me")
    sorter = FileSorter(tmp_path)
    sorter.set_conflicts_strategy("skip")
    result = sorter.sort_files(scan(tmp_path, [move]), dry_run=False)
    assert result.successful_moves == result.failed_moves == 0
    assert result.operations == []
    assert sorter.preview_sort_operation(scan(tmp_path, [move]))[FileCategory.DOCUMENTS] == []
    assert destination.read_text() == "keep me"
    assert Path(move["source"]).exists()
    with pytest.raises(ValueError, match="Overwrite"):
        sorter.set_conflicts_strategy("overwrite")


def test_custom_categories_and_serialization(tmp_path):
    move = make_move(tmp_path, category="Invoices")
    sorter = FileSorter(tmp_path)
    result = sorter.sort_files(scan(tmp_path, [move]), False,
                               custom_folder_names={"Invoices": "Finance/Invoices"})
    assert result.successful_moves == 1
    operation = result.operations[0]
    assert operation.category == "Invoices"
    assert operation.destination_path == tmp_path / "Finance/Invoices/a.txt"
    assert SortOperation.from_dict(operation.to_dict()).category == "Invoices"
    assert sorter.get_operation_history()[0].category == "Invoices"
    assert sorter.undo_operation(operation.operation_id) == (1, 0, [])


def test_dry_run_makes_no_metadata_or_directories(tmp_path):
    move = make_move(tmp_path)
    result = FileSorter(tmp_path).sort_files(scan(tmp_path, [move]))
    assert result.successful_moves == 1
    assert list(tmp_path.iterdir()) == [tmp_path / "a.txt"]


@pytest.mark.parametrize("which", ["source", "destination"])
def test_paths_outside_root(tmp_path, which):
    root = tmp_path / "root"
    root.mkdir()
    move = make_move(root)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside")
    move[which] = str(outside)
    result = FileSorter(root).execute_moves([move])
    assert result["failed_moves"] == 1
    assert result["successful_moves"] == 0
    assert outside.read_text() == "outside"
    assert (root / "a.txt").exists()


@pytest.mark.parametrize("kind", ["source", "source_parent", "destination", "destination_parent", "dangling"])
def test_symlinks_rejected(tmp_path, kind):
    move = make_move(tmp_path)
    target = tmp_path / "real"
    target.mkdir()
    if kind == "source":
        symlink_or_skip(tmp_path / "alias", move["source"])
        move["source"] = str(tmp_path / "alias")
    elif kind == "source_parent":
        os.rename(move["source"], target / "a.txt")
        symlink_or_skip(tmp_path / "alias", target, target_is_directory=True)
        move["source"] = str(tmp_path / "alias/a.txt")
    elif kind == "destination_parent":
        symlink_or_skip(tmp_path / "Documents", target, target_is_directory=True)
    else:
        (tmp_path / "Documents").mkdir()
        symlink_or_skip(Path(move["destination"]), move["source"] if kind == "destination" else tmp_path / "missing")
    result = FileSorter(tmp_path).execute_moves([move])
    assert result["failed_moves"] == 1
    assert result["successful_moves"] == 0


def test_symlink_root_rejected(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    move = make_move(real)
    alias = tmp_path / "alias"
    symlink_or_skip(alias, real, target_is_directory=True)
    with pytest.raises(OSError):
        FileSorter(alias).execute_moves([move])
    assert Path(move["source"]).exists()


@pytest.mark.parametrize("kind", [
    pytest.param("fifo", marks=pytest.mark.skipif(os.name == "nt", reason="Windows has no FIFO support")),
    "directory", "same", "stale", "missing_snapshot", "metadata", "traversal",
])
def test_invalid_moves(tmp_path, kind):
    move = make_move(tmp_path)
    source = Path(move["source"])
    if kind == "fifo":
        source.unlink()
        os.mkfifo(source)
    elif kind == "directory":
        source.unlink()
        source.mkdir()
    elif kind == "same":
        move["destination"] = move["source"]
    elif kind == "stale":
        source.write_text("changed since planning")
    elif kind == "missing_snapshot":
        del move["snapshot"]
    elif kind == "metadata":
        move["destination"] = str(tmp_path / OperationStore.JOURNAL)
    else:
        move["destination"] = str(tmp_path / "x/../a.txt")
    result = FileSorter(tmp_path).execute_moves([move])
    assert result["failed_moves"] == 1
    assert result["successful_moves"] == 0
    assert source.exists()


def test_destination_collision_exact_no_overwrite(tmp_path):
    move = make_move(tmp_path)
    destination = Path(move["destination"])
    destination.parent.mkdir()
    destination.write_text("precious")
    batch = FileSorter(tmp_path).execute_moves([move])
    assert batch["status"] == "failed"
    assert destination.read_text() == "precious"
    assert Path(move["source"]).exists()
    assert not (destination.parent / "a (1).txt").exists()


def test_duplicate_destinations_reject_all(tmp_path):
    first = make_move(tmp_path)
    second = make_move(tmp_path, "b.txt")
    result = FileSorter(tmp_path).execute_moves([first, second])
    assert result["failed_moves"] == 2
    assert all(Path(m["source"]).exists() for m in [first, second])


@requires_posix_links
def test_failures_not_reported_in_legacy_successes(tmp_path, monkeypatch):
    first = make_move(tmp_path)
    second = make_move(tmp_path, "b.txt", "Documents/b.txt")
    original = os.link

    def failing_link(source, destination, **kwargs):
        if source == "b.txt":
            raise OSError(errno.EACCES, "denied")
        return original(source, destination, **kwargs)

    monkeypatch.setattr(os, "link", failing_link)
    # Keep the feature capability check independent of instrumentation.
    monkeypatch.setattr(os, "supports_dir_fd", os.supports_dir_fd | {failing_link})
    sorter = FileSorter(tmp_path)
    result = sorter.sort_files(scan(tmp_path, [first, second]), False)
    assert result.successful_moves == result.failed_moves == 1
    assert len(result.operations) == len(sorter.get_operation_history()) == 1
    assert result.operations[0].source_path.name == "a.txt"


def test_persisted_apply_and_undo_idempotency(tmp_path):
    move = make_move(tmp_path)
    first = FileSorter(tmp_path).execute_moves([move], "operation", "apply-key")
    assert FileSorter(tmp_path).execute_moves([move], idempotency_key="apply-key") == first
    assert FileSorter(tmp_path).execute_moves([move], operation_id="operation") == first
    with pytest.raises(ValueError, match="different moves"):
        FileSorter(tmp_path).execute_moves([], idempotency_key="apply-key")
    undone = FileSorter(tmp_path).undo_batch("operation", "undo-key")
    assert FileSorter(tmp_path).undo_batch("operation", "undo-key") == undone
    # A newly occupied destination must not be mistaken for another undo target.
    Path(move["destination"]).write_text("unrelated")
    assert FileSorter(tmp_path).undo_batch("operation")["successful_undos"] == 1
    assert Path(move["destination"]).read_text() == "unrelated"
    assert Path(move["source"]).read_text() == "original content"
    assert FileSorter(tmp_path).execute_moves([move], "operation")["undo_status"] == "undone"


def test_partial_undo_occupied_source_retry(tmp_path):
    a = make_move(tmp_path)
    b = make_move(tmp_path, "b.txt", "Documents/b.txt")
    sorter = FileSorter(tmp_path)
    sorter.execute_moves([a, b], "batch")
    Path(a["source"]).write_text("new source occupant")
    preview = sorter.preview_undo("batch")
    assert len(preview["ready"]) == len(preview["conflicts"]) == 1
    result = sorter.undo_batch("batch", "first-attempt")
    assert result["undo_status"] == "partial"
    assert result["successful_undos"] == result["failed_undos"] == 1
    Path(a["source"]).unlink()
    assert sorter.undo_batch("batch", "first-attempt")["undo_status"] == "partial"
    result = sorter.undo_batch("batch", "retry")
    assert result["undo_status"] == "undone"
    assert result["successful_undos"] == 2
    assert result["undo_errors"] == []


def test_undo_detects_content_change_even_with_restored_mtime(tmp_path):
    move = make_move(tmp_path)
    sorter = FileSorter(tmp_path)
    sorter.execute_moves([move], "batch")
    destination = Path(move["destination"])
    original = destination.stat()
    destination.write_text("X" * original.st_size)
    os.utime(destination, ns=(original.st_atime_ns, original.st_mtime_ns))
    assert sorter.preview_undo("batch")["ready"] == []
    assert sorter.undo_batch("batch")["failed_undos"] == 1
    assert not Path(move["source"]).exists()


@pytest.mark.parametrize("contents", ["{broken", "null", "[]", '{"version":1,"root":"wrong","batches":[]}'])
def test_corrupt_journal_fails_closed(tmp_path, contents):
    move = make_move(tmp_path)
    journal = tmp_path / OperationStore.JOURNAL
    journal.write_text(contents)
    with pytest.raises(JournalError):
        FileSorter(tmp_path).execute_moves([move])
    assert Path(move["source"]).exists()
    assert journal.read_text() == contents
    assert not Path(move["destination"]).exists()


def test_journal_symlink_fails_closed(tmp_path):
    move = make_move(tmp_path)
    target = tmp_path / "target"
    target.write_text("do not touch")
    symlink_or_skip(tmp_path / OperationStore.JOURNAL, target)
    with pytest.raises(JournalError):
        FileSorter(tmp_path).execute_moves([move])
    assert target.read_text() == "do not touch"


def test_initial_journal_failure_prevents_mutation(tmp_path, monkeypatch):
    move = make_move(tmp_path)

    def fail(*args):
        raise JournalError("disk full")

    monkeypatch.setattr(type(FileSorter(tmp_path)._store), "save", fail)
    with pytest.raises(JournalError):
        FileSorter(tmp_path).execute_moves([move])
    assert Path(move["source"]).exists()
    assert not Path(move["destination"]).parent.exists()


@requires_posix_replace
def test_atomic_replace_failure_preserves_previous_journal(tmp_path, monkeypatch):
    first = make_move(tmp_path)
    FileSorter(tmp_path).execute_moves([first], "first")
    previous = (tmp_path / OperationStore.JOURNAL).read_bytes()
    second = make_move(tmp_path, "b.txt", "Documents/b.txt")

    def fail(*args, **kwargs):
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(JournalError):
        FileSorter(tmp_path).execute_moves([second])
    assert (tmp_path / OperationStore.JOURNAL).read_bytes() == previous
    assert Path(second["source"]).exists()


@pytest.mark.parametrize("stage", [
    "directory_intent",
    pytest.param("link_intent", marks=requires_posix_links),
    pytest.param("unlink_intent", marks=requires_posix_links),
    "completed",
])
def test_journal_failure_at_each_transition_is_conservative(tmp_path, monkeypatch, stage):
    move = make_move(tmp_path)
    store_type = type(FileSorter(tmp_path)._store)
    record = store_type.record

    def fail_stage(self, fd, data, move, **kwargs):
        if move["status"] == stage:
            raise JournalError("power loss at " + stage)
        return record(self, fd, data, move, **kwargs)

    monkeypatch.setattr(store_type, "record", fail_stage)
    with pytest.raises(JournalError):
        FileSorter(tmp_path).execute_moves([move], "crash")
    monkeypatch.setattr(store_type, "record", record)
    batch = FileSorter(tmp_path).list_batches()[0]
    assert Path(move["source"]).exists() or Path(move["destination"]).exists()
    if stage == "completed":
        assert batch["successful_moves"] == 1
        assert FileSorter(tmp_path).undo_batch("crash")["undo_status"] == "undone"
    elif stage == "unlink_intent":
        assert batch["status"] == "recovery_required"
        assert Path(move["source"]).exists() and Path(move["destination"]).exists()
    else:
        assert not Path(move["destination"]).exists()
    assert FileSorter(tmp_path).execute_moves([move], "crash")["status"] == batch["status"]


def test_recover_interrupted_undo(tmp_path, monkeypatch):
    move = make_move(tmp_path)
    FileSorter(tmp_path).execute_moves([move], "batch")
    store_type = type(FileSorter(tmp_path)._store)
    save = store_type.save

    def fail_after_undo(self, fd, data):
        if data["batches"][0]["moves"][0].get("undo_status") == "undone":
            raise JournalError("crashed after undo unlink")
        return save(self, fd, data)

    monkeypatch.setattr(store_type, "save", fail_after_undo)
    with pytest.raises(JournalError):
        FileSorter(tmp_path).undo_batch("batch", "key")
    monkeypatch.setattr(store_type, "save", save)
    recovered = FileSorter(tmp_path).undo_batch("batch", "key")
    assert recovered["undo_status"] == "undone"
    assert recovered["successful_undos"] == 1
    assert Path(move["source"]).exists()


@requires_posix_links
def test_destination_race_exclusive_link_does_not_overwrite(tmp_path, monkeypatch):
    move = make_move(tmp_path)
    original = os.link

    def racing_link(source, destination, **kwargs):
        Path(move["destination"]).write_text("race winner")
        return original(source, destination, **kwargs)

    monkeypatch.setattr(os, "link", racing_link)
    monkeypatch.setattr(os, "supports_dir_fd", os.supports_dir_fd | {racing_link})
    result = FileSorter(tmp_path).execute_moves([move])
    assert result["successful_moves"] == 0
    assert Path(move["source"]).exists()
    assert Path(move["destination"]).read_text() == "race winner"


@requires_posix_links
def test_cross_device_rejected_without_copy(tmp_path, monkeypatch):
    move = make_move(tmp_path)

    def cross_device(*args, **kwargs):
        raise OSError(errno.EXDEV, "Cross-device link")

    monkeypatch.setattr(os, "link", cross_device)
    monkeypatch.setattr(os, "supports_dir_fd", os.supports_dir_fd | {cross_device})
    result = FileSorter(tmp_path).execute_moves([move])
    assert result["failed_moves"] == 1
    assert Path(move["source"]).exists()
    assert not Path(move["destination"]).exists()


def test_legacy_history_is_preserved_and_unverified_undo_refused(tmp_path):
    move = make_move(tmp_path)
    Path(move["destination"]).parent.mkdir()
    os.rename(move["source"], move["destination"])
    legacy = [dict(source_path=move["source"], destination_path=move["destination"],
                   operation_id="legacy", category="Invoices", timestamp="2025-01-01T00:00:00")]
    history = tmp_path / OperationStore.LEGACY
    history.write_text(json.dumps(legacy))
    original = history.read_bytes()
    sorter = FileSorter(tmp_path)
    assert sorter.get_operation_history()[0].category == "Invoices"
    assert "fingerprint" in sorter.preview_undo("legacy")["conflicts"][0]["error"]
    assert sorter.undo_operation("legacy")[0:2] == (0, 1)
    assert history.read_bytes() == original
    assert Path(move["destination"]).exists()


def test_cancellation_and_callback(tmp_path):
    moves = [make_move(tmp_path, f"{i}.txt", f"Documents/{i}.txt") for i in range(3)]
    cancelled = threading.Event()
    observed = []

    def progress(current, total):
        observed.append((current, total))
        cancelled.set()

    result = FileSorter(tmp_path).execute_moves(moves, progress_callback=progress, cancel_event=cancelled)
    assert result["successful_moves"] == 1
    assert result["status"] == "cancelled"
    assert len(result["moves"]) == len(observed) == 3


def _locked_worker(root, connection):
    connection.send("waiting")
    batches = FileSorter(root).list_batches()
    connection.send(len(batches))
    connection.close()


def test_cross_process_lock_serializes_and_is_not_deleted(tmp_path):
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    store = FileSorter(tmp_path)._store
    with store.locked():
        inode = (tmp_path / OperationStore.LOCK).stat().st_ino
        process = context.Process(target=_locked_worker, args=(tmp_path, child))
        process.start()
        assert parent.poll(10)
        assert parent.recv() == "waiting"
        assert not parent.poll(0.2)
    assert parent.poll(10)
    assert parent.recv() == 0
    process.join(10)
    assert process.exitcode == 0
    assert (tmp_path / OperationStore.LOCK).stat().st_ino == inode


def logged_status(root):
    """The status on disk of the only move in a running batch."""
    journal = json.loads((root / OperationStore.JOURNAL).read_text())
    header, *entries = [json.loads(line.split(" ", 1)[1])
                        for line in (root / OperationStore.LOG).read_text().splitlines()]
    assert (journal["version"], journal["log"]) == (2, header["log"])
    return entries[-1][-1][1]["status"]


@requires_posix_links
def test_write_ahead_precedes_each_file_mutation(tmp_path, monkeypatch):
    move = make_move(tmp_path)
    mkdir, link, unlink = os.mkdir, os.link, os.unlink
    observed = []

    def state():
        return logged_status(tmp_path)

    def checked_mkdir(name, *args, **kwargs):
        if name == "Documents":
            observed.append(state())
            assert state() == "directory_intent"
        return mkdir(name, *args, **kwargs)

    def checked_link(*args, **kwargs):
        observed.append(state())
        assert state() == "link_intent"
        return link(*args, **kwargs)

    def checked_unlink(name, *args, **kwargs):
        if name == "a.txt":
            observed.append(state())
            assert state() == "unlink_intent"
        return unlink(name, *args, **kwargs)

    monkeypatch.setattr(os, "mkdir", checked_mkdir)
    monkeypatch.setattr(os, "link", checked_link)
    monkeypatch.setattr(os, "unlink", checked_unlink)
    monkeypatch.setattr(os, "supports_dir_fd", os.supports_dir_fd | {checked_link})
    assert FileSorter(tmp_path).execute_moves([move])["successful_moves"] == 1
    assert observed == ["directory_intent", "link_intent", "unlink_intent"]


def test_journal_fsync_failure_prevents_any_move(tmp_path, monkeypatch):
    move = make_move(tmp_path)

    def fail(*args):
        raise OSError(errno.EIO, "fsync failed")

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(JournalError, match="fsync failed"):
        FileSorter(tmp_path).execute_moves([move])
    assert Path(move["source"]).exists()
    assert not Path(move["destination"]).exists()


def test_source_replaced_with_same_bytes_and_time_is_stale(tmp_path):
    move = make_move(tmp_path)
    source = Path(move["source"])
    info = source.stat()
    source.rename(tmp_path / "old-inode")
    source.write_text("original content")
    os.utime(source, ns=(info.st_atime_ns, info.st_mtime_ns))
    batch = FileSorter(tmp_path).execute_moves([move])
    assert batch["failed_moves"] == 1
    assert "stale" in batch["errors"][0]


def test_undo_symlink_destination_and_missing_file_are_conflicts(tmp_path):
    a = make_move(tmp_path)
    b = make_move(tmp_path, "b.txt", "Documents/b.txt")
    sorter = FileSorter(tmp_path)
    sorter.execute_moves([a, b], "batch")
    Path(a["destination"]).unlink()
    symlink_or_skip(Path(a["destination"]), b["destination"])
    Path(b["destination"]).unlink()
    preview = sorter.preview_undo("batch")
    assert len(preview["conflicts"]) == 2
    assert sorter.undo_batch("batch")["failed_undos"] == 2
    assert Path(a["destination"]).is_symlink()


def test_corrupt_legacy_history_not_discarded(tmp_path):
    move = make_move(tmp_path)
    legacy = tmp_path / OperationStore.LEGACY
    legacy.write_text("{corrupt")
    with pytest.raises(JournalError):
        FileSorter(tmp_path).execute_moves([move])
    assert legacy.read_text() == "{corrupt"
    assert Path(move["source"]).exists()


def test_history_is_not_truncated(tmp_path):
    records = [dict(source_path=str(tmp_path / f"old-{i}"),
                    destination_path=str(tmp_path / f"new-{i}"), category="Documents",
                    operation_id=f"op-{i}", timestamp="2025-01-01T00:00:00") for i in range(1001)]
    history = tmp_path / OperationStore.LEGACY
    history.write_text(json.dumps(records))
    original = history.read_bytes()
    move = make_move(tmp_path)
    sorter = FileSorter(tmp_path)
    sorter.execute_moves([move])
    assert len(sorter.get_operation_history()) == 1002
    assert history.read_bytes() == original


def test_idempotency_operation_id_and_key_must_not_select_different_batches(tmp_path):
    sorter = FileSorter(tmp_path)
    sorter.execute_moves([], "one", "key-one")
    sorter.execute_moves([], "two", "key-two")
    with pytest.raises(ValueError, match="different batches"):
        sorter.execute_moves([], "one", "key-two")
    assert len(sorter.list_batches()) == 2


def _crash_worker(root, move, stage):
    store_type = type(FileSorter(root)._store)
    record = store_type.record

    def crash(self, fd, data, move, **kwargs):
        record(self, fd, data, move, **kwargs)
        if move["status"] == stage:
            os._exit(31)

    store_type.record = crash
    FileSorter(root).execute_moves([move], "crashed")


@pytest.mark.parametrize("stage,expected", [
    pytest.param("link_intent", "failed", marks=requires_posix_links),
    pytest.param("unlink_intent", "recovery_required", marks=requires_posix_links),
    ("completed", "completed"),
])
def test_process_death_releases_lock_and_recovers(tmp_path, stage, expected):
    move = make_move(tmp_path)
    process = multiprocessing.get_context("spawn").Process(target=_crash_worker,
                                                           args=(tmp_path, move, stage))
    process.start()
    process.join(10)
    assert process.exitcode == 31
    batch = FileSorter(tmp_path).list_batches()[0]
    assert batch["status"] == expected
    assert Path(move["source"]).exists() or Path(move["destination"]).exists()
    if stage == "unlink_intent":
        assert Path(move["source"]).exists() and Path(move["destination"]).exists()
        assert FileSorter(tmp_path).preview_undo("crashed")["ready"] == []


def test_recovery_does_not_claim_modified_destination(tmp_path, monkeypatch):
    move = make_move(tmp_path)
    store_type = type(FileSorter(tmp_path)._store)
    save = store_type.save

    def fail_completion(self, fd, data):
        if data["batches"][0]["moves"][0]["status"] == "completed":
            raise JournalError("crashed")
        save(self, fd, data)

    monkeypatch.setattr(store_type, "save", fail_completion)
    with pytest.raises(JournalError):
        FileSorter(tmp_path).execute_moves([move], "batch")
    monkeypatch.setattr(store_type, "save", save)
    Path(move["destination"]).write_text("changed externally")
    batch = FileSorter(tmp_path).list_batches()[0]
    assert batch["status"] == "recovery_required"
    assert batch["successful_moves"] == 0
    assert Path(move["destination"]).read_text() == "changed externally"


def test_existing_unrelated_directory_survives_undo(tmp_path):
    move = make_move(tmp_path)
    unrelated = tmp_path / "Documents/unrelated"
    unrelated.mkdir(parents=True)
    (unrelated / "keep").write_text("keep")
    sorter = FileSorter(tmp_path)
    sorter.execute_moves([move], "batch")
    sorter.undo_batch("batch")
    assert (unrelated / "keep").read_text() == "keep"


def test_cli_relative_root_and_scanner_paths(tmp_path, monkeypatch):
    root = tmp_path / "input"
    root.mkdir()
    move = make_move(root)
    scanned = scan(root, [move])
    scanned.scanned_path = Path("input")
    scanned.files_by_category[FileCategory.DOCUMENTS][0].path = Path("input/a.txt")
    monkeypatch.chdir(tmp_path)
    result = FileSorter(Path("input")).sort_files(scanned, False)
    assert result.successful_moves == 1
    assert (root / "Documents/a.txt").exists()


def test_cancelling_a_large_batch_writes_the_journal_once(tmp_path, monkeypatch):
    moves = [make_move(tmp_path, f"{i}.txt", f"Documents/{i}.txt") for i in range(50)]
    cancelled, saves = threading.Event(), []
    sorter = FileSorter(tmp_path)
    store = type(sorter._store)  # Windows has its own.
    save = store.save

    def counted(self, root_fd, data):
        if cancelled.is_set():
            saves.append(1)
        return save(self, root_fd, data)

    monkeypatch.setattr(store, "save", counted)
    result = sorter.execute_moves(
        moves, progress_callback=lambda *_: cancelled.set(), cancel_event=cancelled)
    assert result["status"] == "cancelled"
    assert result["successful_moves"] == 1
    assert sum(move["status"] == "cancelled" for move in result["moves"]) == 49
    assert len(saves) == 1
    assert FileSorter(tmp_path).list_batches()[0]["status"] == "cancelled"


def test_journal_is_written_twice_however_many_files_move(tmp_path, monkeypatch):
    moves = [make_move(tmp_path, f"{i}.txt", f"Documents/{i}.txt") for i in range(50)]
    sorter, saves = FileSorter(tmp_path), []
    store = type(sorter._store)
    save = store.save
    monkeypatch.setattr(store, "save", lambda *args: (saves.append(1), save(*args)))
    assert sorter.execute_moves(moves, "batch")["successful_moves"] == 50
    assert len(saves) == 2
    saves.clear()
    assert sorter.undo_batch("batch")["successful_undos"] == 50
    assert len(saves) == 2
    assert json.loads((tmp_path / OperationStore.JOURNAL).read_text())["version"] == 1
    assert not (tmp_path / OperationStore.LOG).exists()


class Crash(BaseException):
    """The process stops here; nothing may handle it."""


@pytest.mark.parametrize("undo", [False, True])
def test_a_crash_at_any_point_never_loses_a_file(tmp_path, monkeypatch, undo):
    fsync = os.fsync
    for point in range(200):
        root = tmp_path / str(point)
        root.mkdir()
        moves = [make_move(root, f"{i}.txt", f"Documents/{i}.txt") for i in range(3)]
        if undo:
            FileSorter(root).execute_moves(moves, "batch")
        calls = iter(range(point))

        def crash(fd):
            if next(calls, None) is None:
                raise Crash
            fsync(fd)

        monkeypatch.setattr(os, "fsync", crash)
        try:
            if undo:
                FileSorter(root).undo_batch("batch")
            else:
                FileSorter(root).execute_moves(moves, "batch")
            finished = True
        except Crash:
            finished = False
        monkeypatch.setattr(os, "fsync", fsync)

        batches = FileSorter(root).list_batches()
        recorded = batches[0]["moves"] if batches else [dict(status="cancelled")] * 3
        for move, result in zip(moves, recorded):
            there = (Path(move["source"]).exists(), Path(move["destination"]).exists())
            state = result.get("undo_status") if undo else result["status"]
            if there == (True, True):
                assert state == ("conflict" if undo else "recovery_conflict")
            elif undo:
                # A file that was not reached is still recorded as moved.
                assert there == ((True, False) if state == "undone" else (False, True))
            else:
                assert there == ((False, True) if state == "completed" else (True, False))
        # Whatever is left can be read again and used for the next batch.
        extra = make_move(root, "extra.txt", "Documents/extra.txt")
        assert FileSorter(root).execute_moves([extra], "next")["successful_moves"] == 1
        if finished:
            break
    assert finished and point > 5


def _unfinished(root, monkeypatch):
    """Stop a batch of three after the second file has moved."""
    moves = [make_move(root, f"{i}.txt", f"Documents/{i}.txt") for i in range(3)]
    store = type(FileSorter(root)._store)
    record = store.record

    def stop(self, fd, data, move, **kwargs):
        record(self, fd, data, move, **kwargs)
        if move["id"] == "1.txt" and move["status"] == "completed":
            raise Crash

    with monkeypatch.context() as patch:
        patch.setattr(store, "record", stop)
        with pytest.raises(Crash):
            FileSorter(root).execute_moves(moves, "batch")
    return root / OperationStore.LOG


def test_recovery_ignores_a_line_that_was_still_being_written(tmp_path, monkeypatch):
    log = _unfinished(tmp_path, monkeypatch)
    log.write_bytes(log.read_bytes() + b'00000000 [[2, {"status": "completed"')
    batch = FileSorter(tmp_path).list_batches()[0]
    assert [move["status"] for move in batch["moves"]] == ["completed", "completed", "cancelled"]
    assert not log.exists()
    assert FileSorter(tmp_path).undo_batch("batch")["successful_undos"] == 2


@pytest.mark.parametrize("damage", ["missing", "changed", "another", "link"])
def test_damaged_log_fails_closed(tmp_path, monkeypatch, damage):
    log = _unfinished(tmp_path, monkeypatch)
    journal = tmp_path / OperationStore.JOURNAL
    before, contents = journal.read_bytes(), log.read_bytes()
    log.unlink()
    if damage == "changed":
        log.write_bytes(contents.replace(b"intent", b"INTENT", 1))
    elif damage == "another":
        line = b'{"log": "other", "batch": "batch"}'
        log.write_bytes(b"%08x %s\n" % (zlib.crc32(line), line))
    elif damage == "link":
        (tmp_path / "elsewhere").write_bytes(contents)
        symlink_or_skip(log, tmp_path / "elsewhere")
    with pytest.raises(JournalError):
        FileSorter(tmp_path).list_batches()
    assert journal.read_bytes() == before


def test_changes_during_a_batch_are_still_noticed(tmp_path):
    """Contents are checked when a file's turn comes, not only at the start."""
    moves = [make_move(tmp_path, f"{i}.txt", f"Documents/{i}.txt") for i in range(2)]

    def edit(current, total):
        if current == 1:
            Path(moves[1]["source"]).write_text("edited meanwhile, by someone else")

    batch = FileSorter(tmp_path).execute_moves(moves, progress_callback=edit)
    assert [move["status"] for move in batch["moves"]] == ["completed", "failed"]
    assert Path(moves[1]["source"]).read_text() == "edited meanwhile, by someone else"

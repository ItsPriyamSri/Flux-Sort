"""CLI-compatible sorting facade over the shared durable safety engine."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union
import os
import uuid

from .file_detector import FileCategory
from .file_scanner import ScanResult
from .operation_store import OperationStore, category_value


Category = Union[FileCategory, str]


def _category(value):
    value = category_value(value)
    try:
        return FileCategory(value)
    except ValueError:
        return value


@dataclass
class SortOperation:
    source_path: Path
    destination_path: Path
    category: Category
    operation_id: str
    timestamp: datetime

    def __post_init__(self):
        self.category = _category(self.category)

    def to_dict(self) -> dict:
        return dict(source_path=str(self.source_path), destination_path=str(self.destination_path),
                    category=category_value(self.category), operation_id=self.operation_id,
                    timestamp=self.timestamp.isoformat())

    @classmethod
    def from_dict(cls, data: dict) -> 'SortOperation':
        return cls(Path(data['source_path']), Path(data['destination_path']),
                   _category(data['category']), data['operation_id'],
                   datetime.fromisoformat(data['timestamp']))


@dataclass
class SortResult:
    operations: List[SortOperation]
    successful_moves: int
    failed_moves: int
    total_size_moved: int
    duration: float
    errors: List[str]
    dry_run: bool

    @property
    def total_size_moved_mb(self) -> float:
        return round(self.total_size_moved / (1024 * 1024), 2)


class FileSorter:
    def __init__(self, base_directory: Path):
        if os.name == "nt":
            from .windows_operations import WindowsOperationStore
            self._store = WindowsOperationStore(base_directory)
        else:
            self._store = OperationStore(base_directory)
        self.base_directory = self._store.root
        self.history_file = self.base_directory / OperationStore.LEGACY
        self.conflicts_strategy = "rename"

    def execute_moves(self, moves: list[dict], operation_id: str | None = None,
                      idempotency_key: str | None = None, progress_callback=None,
                      cancel_event=None) -> dict:
        """Apply exact destinations without overwrite, under a per-root OS lock.

        Each move requires id/source/destination/category and a snapshot with
        size, mtime_ns, device, inode. Relative paths are relative to the root.
        progress_callback(current, total) runs after each item while locked
        (callbacks must not reenter this root's store). cancel_event.is_set()
        is checked between items. Journal failures raise
        JournalError and stop immediately; file failures are returned per item.
        Retrying an operation ID/key returns its persisted batch, never reapplies.
        """
        return self._store.execute(moves, operation_id, idempotency_key,
                                   progress_callback, cancel_event)

    def list_batches(self) -> list[dict]:
        """Newest first, including conservative recovery and legacy records."""
        return self._store.list_batches()

    def preview_undo(self, operation_id: str) -> dict:
        return self._store.preview_undo(operation_id)

    def undo_batch(self, operation_id: str, idempotency_key: str | None = None) -> dict:
        """Undo verified files only; counts are cumulative, already-undone items skipped.

        A new key (or no key) may retry unresolved conflicts after user repair.
        Reusing an undo key returns the persisted result without retrying items.
        No directories are removed, including ones originally created by sorting.
        """
        return self._store.undo(operation_id, idempotency_key)

    def _get_folder_names(self, custom_names=None):
        names = {category: category.value for category in FileCategory}
        names.update({FileCategory.SYSTEM: "System Files", FileCategory.MOBILE: "Mobile Apps",
                      FileCategory.WEB: "Web Files", FileCategory.DATA: "Data Files"})
        if custom_names:
            names.update({_category(key): value for key, value in custom_names.items()})
        return names

    def _plan(self, scan_result, custom_names=None):
        names = self._get_folder_names(custom_names)
        moves, errors, reserved = [], [], set()
        with self._store.opened_root() as root_fd:
            for raw_category, files in scan_result.files_by_category.items():
                category = _category(raw_category)
                for info in files:
                    try:
                        if self.conflicts_strategy == "overwrite":
                            raise ValueError("Overwrite is unsupported without a recoverable backup")
                        # Scanner paths retain the caller's cwd-relative prefix;
                        # execute_moves, in contrast, accepts root-relative paths.
                        source = self._store.path(Path(info.path).absolute())
                        source_snapshot = self._store.inspect(root_fd, source)
                        if source_snapshot is None:
                            raise ValueError("Source does not exist")
                        if info.snapshot is not None and source_snapshot != info.snapshot:
                            raise ValueError("Source changed since scan; scan again")
                        folder = self.base_directory / names.get(category, category_value(category))
                        destination = self._store.path(folder / info.name)
                        # Reject unchanged moves rather than inventing a new name.
                        if source == destination:
                            raise ValueError("Source and destination are unchanged")
                        original = destination
                        count = 0
                        while True:
                            # lstat semantics reject symlink/special destinations.
                            occupied = self._store.inspect(root_fd, destination) is not None
                            if not occupied and destination not in reserved:
                                break
                            if self.conflicts_strategy == "skip":
                                destination = None
                                break
                            count += 1
                            destination = original.with_name(f"{original.stem} ({count}){original.suffix}")
                        if destination is None:
                            continue
                        reserved.add(destination)
                        moves.append(dict(id=str(uuid.uuid4()), source=str(source),
                            destination=str(destination), category=category_value(category),
                            snapshot=source_snapshot))
                    except (OSError, ValueError, TypeError) as exc:
                        errors.append(f"Error processing {info.path}: {exc}")
        return moves, errors

    def sort_files(self, scan_result: ScanResult, dry_run: bool = True,
                   create_category_folders: bool = True,
                   custom_folder_names: Optional[Dict[Category, str]] = None) -> SortResult:
        """Use the same conflict-aware plan for previews and execution.

        create_category_folders remains accepted for CLI compatibility. As with
        the original lazy move path, needed parents are created regardless of
        this flag; empty category directories are no longer eagerly created.
        Skipped files are neither successes nor failures.
        """
        start = datetime.now()
        operation_id = str(uuid.uuid4())
        moves, errors = self._plan(scan_result, custom_folder_names)
        failed = len(errors)
        if not dry_run and moves:
            batch = self.execute_moves(moves, operation_id=operation_id)
            moves = [move for move in batch['moves'] if move['status'] == 'completed']
            failed += batch['failed_moves']
            errors.extend(batch['errors'])
        operations = [SortOperation(Path(move['source']), Path(move['destination']),
                      _category(move['category']), operation_id, start) for move in moves]
        return SortResult(operations, len(operations), failed,
                          sum(move['snapshot']['size'] for move in moves),
                          (datetime.now() - start).total_seconds(), errors, dry_run)

    def preview_sort_operation(self, scan_result: ScanResult) -> Dict[Category, List[Tuple[Path, Path]]]:
        moves, _ = self._plan(scan_result)
        result = {_category(category): [] for category in scan_result.files_by_category}
        for move in moves:
            result[_category(move['category'])].append((Path(move['source']), Path(move['destination'])))
        return result

    def set_conflicts_strategy(self, strategy: str) -> None:
        if strategy == 'overwrite':
            raise ValueError("Overwrite is unsupported: no recoverable backup; use rename or skip")
        if strategy not in ('rename', 'skip'):
            raise ValueError(f"Invalid strategy: {strategy}")
        self.conflicts_strategy = strategy

    def get_operation_history(self, limit: Optional[int] = None) -> List[SortOperation]:
        operations = []
        for batch in self.list_batches():
            for move in reversed(batch['moves']):
                if move['status'] not in ('completed', 'legacy'):
                    continue
                try:
                    operations.append(SortOperation(self._store.path(move['source']),
                        self._store.path(move['destination']), _category(move['category']),
                        batch['id'], datetime.fromisoformat(batch['created_at'])))
                except (ValueError, TypeError):
                    # Unsafe legacy path/category records are never exposed as
                    # usable history, but their original file remains untouched.
                    continue
        return operations[:limit] if limit else operations

    def undo_operation(self, operation_id: str) -> Tuple[int, int, List[str]]:
        try:
            batch = self.undo_batch(operation_id)
            return batch['successful_undos'], batch['failed_undos'], batch['undo_errors']
        except (ValueError, OSError, RuntimeError) as exc:
            return 0, 0, [str(exc)]

    def _save_operation_history(self, operations: List[SortOperation]) -> None:
        """Compatibility for old callers that moved files outside this engine.

        Such records lack write-ahead provenance and cannot be safely undone.
        Preserve them as legacy records, never invent a successful fingerprint.
        """
        with self._store.locked() as root_fd:
            data = self._store.load(root_fd)
            for operation in operations:
                batch = next((b for b in data['batches'] if b['id'] == operation.operation_id), None)
                if batch is None:
                    batch = self._store.new_batch(operation.operation_id)
                    batch['created_at'] = operation.timestamp.isoformat()
                    data['batches'].append(batch)
                elif batch.get('request_hash'):
                    raise ValueError("Cannot append legacy records to a journaled batch")
                batch['moves'].append(dict(id=str(uuid.uuid4()), source=str(operation.source_path),
                    destination=str(operation.destination_path), category=category_value(operation.category),
                    status='legacy'))
                self._store.summarize(batch)
            self._store.save(root_fd, data)

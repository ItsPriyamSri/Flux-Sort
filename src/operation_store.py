"""Durable, no-clobber file operations.

The journal is independent of the legacy history, which is never rewritten.
This adapter requires POSIX dir-fd/no-follow primitives; Windows overrides the
I/O primitives in windows_operations while reusing the journal state machine.
Advisory locks serialize cooperating processes, not arbitrary filesystem writers.
"""

import copy
import hashlib
import json
import os
import stat
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


class JournalError(RuntimeError):
    """Persistence is unavailable or invalid; no further mutations are allowed."""


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def snapshot(info):
    return dict(size=info.st_size, mtime_ns=info.st_mtime_ns,
                device=info.st_dev, inode=info.st_ino)


def category_value(category):
    value = getattr(category, "value", category)
    if not isinstance(value, str) or not value:
        raise ValueError("category must be a nonempty string")
    return value


def is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & 0x400)


class OperationStore:
    JOURNAL = ".fluxsort_operations.json"
    LOCK = ".fluxsort.lock"
    LEGACY = ".fluxsort_history.json"

    def __init__(self, root):
        if ".." in Path(root).parts:
            raise ValueError("Parent traversal is not allowed in the root")
        self.root = Path(os.path.abspath(root))

    def path(self, value):
        path = Path(value)
        if not path.is_absolute():
            path = self.root / path
        # Do not normalize away a symlink followed by '..'.
        if ".." in path.parts:
            raise ValueError("Parent traversal is not allowed")
        path = Path(os.path.abspath(path))
        try:
            parts = path.relative_to(self.root).parts
        except ValueError as exc:
            raise ValueError("Path is outside root") from exc
        if not parts or parts[0].startswith(".fluxsort"):
            raise ValueError("Root and FluxSort metadata paths are reserved")
        return path

    @staticmethod
    def _flags():
        if (os.name != "posix" or not hasattr(os, "O_NOFOLLOW")
                or os.link not in os.supports_dir_fd):
            raise OSError("Safe dir-fd file operations are unsupported on this platform")
        return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

    def _open_root(self):
        flags = self._flags()
        fd = os.open(self.root.anchor, flags)
        try:
            for part in self.root.parts[1:]:
                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            return fd
        except BaseException:
            os.close(fd)
            raise

    @contextmanager
    def opened_root(self):
        """Own a platform-specific root for read-only planning."""
        root_fd = self._open_root()
        try:
            yield root_fd
        finally:
            os.close(root_fd)

    @contextmanager
    def locked(self):
        self._flags()  # Report unsupported platforms clearly before importing fcntl.
        import fcntl
        root_fd = self._open_root()
        lock_fd = None
        try:
            lock_fd = os.open(self.LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                              0o600, dir_fd=root_fd)
            info = os.fstat(lock_fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise JournalError("Unsafe lock file")
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            yield root_fd
        finally:
            if lock_fd is not None:
                os.close(lock_fd)  # Never remove a lock file: waiters own its inode.
            os.close(root_fd)

    @contextmanager
    def parent(self, root_fd, path, create=None):
        parts = self.path(path).relative_to(self.root).parts
        fd = os.dup(root_fd)
        try:
            for part in parts[:-1]:
                try:
                    child = os.open(part, self._flags(), dir_fd=fd)
                except FileNotFoundError:
                    if create is None:
                        raise
                    create()  # Durable directory intent before every mkdir.
                    os.mkdir(part, 0o755, dir_fd=fd)
                    os.fsync(fd)
                    child = os.open(part, self._flags(), dir_fd=fd)
                os.close(fd)
                fd = child
            yield fd, parts[-1]
        finally:
            os.close(fd)

    def inspect(self, root_fd, path):
        """Return a regular file's snapshot, or None if a component is absent."""
        try:
            with self.parent(root_fd, path) as (fd, name):
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if is_link(info) or not stat.S_ISREG(info.st_mode):
                    raise ValueError("Symlinks, reparse points and special files are forbidden")
                return snapshot(info)
        except FileNotFoundError:
            return None

    def fingerprint(self, root_fd, path, expected=None):
        with self.parent(root_fd, path) as (fd, name):
            file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                              dir_fd=fd)
            try:
                info = os.fstat(file_fd)
                if is_link(info) or not stat.S_ISREG(info.st_mode):
                    raise ValueError("Not a regular file")
                before = snapshot(info)
                if expected is not None and before != expected:
                    raise ValueError("Source snapshot is stale")
                digest = hashlib.sha256()
                while True:
                    block = os.read(file_fd, 1024 * 1024)
                    if not block:
                        break
                    digest.update(block)
                after = os.fstat(file_fd)
                if snapshot(after) != before or after.st_ctime_ns != info.st_ctime_ns:
                    raise ValueError("File changed while reading")
                return dict(snapshot=before, sha256=digest.hexdigest())
            finally:
                os.close(file_fd)

    def _read_json(self, root_fd, name):
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=root_fd)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise JournalError(f"Cannot open {name}: {exc}") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise JournalError(f"Unsafe metadata file: {name}")
            with os.fdopen(fd, "r", encoding="utf-8") as stream:
                fd = None
                value = json.load(stream, object_pairs_hook=_unique_object)
                if value is None:
                    raise ValueError("Null is not a valid journal/history")
                return value
        except (ValueError, OSError) as exc:
            raise JournalError(f"Cannot read {name}: {exc}") from exc
        finally:
            if fd is not None:
                os.close(fd)

    def save(self, root_fd, data):
        """Atomically publish and fsync the entire journal, or fail closed."""
        name = f".fluxsort-journal-{uuid.uuid4().hex}.tmp"
        fd = None
        try:
            payload = json.dumps(data, allow_nan=False).encode("utf-8")
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=root_fd)
            with os.fdopen(fd, "wb") as stream:
                fd = None
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.JOURNAL, src_dir_fd=root_fd, dst_dir_fd=root_fd)
            os.fsync(root_fd)
        except (OSError, ValueError, TypeError) as exc:
            raise JournalError(f"Journal write failed: {exc}") from exc
        finally:
            if fd is not None:
                os.close(fd)
            try:
                os.unlink(name, dir_fd=root_fd)
            except OSError:
                # A leftover private temp is harmless; cleanup must not mask a
                # JournalError and accidentally turn it into a retryable file error.
                pass

    def load(self, root_fd):
        data = self._read_json(root_fd, self.JOURNAL)
        if data is None:
            data = dict(version=1, root=str(self.root), batches=[])
        try:
            if (data["version"] != 1 or data["root"] != str(self.root)
                    or not isinstance(data["batches"], list)):
                raise ValueError("Invalid journal header")
            ids = set()
            keys = {"apply_keys": set(), "undo_keys": set()}
            for batch in data["batches"]:
                if (not isinstance(batch["id"], str) or not batch["id"]
                        or batch["id"] in ids or batch["id"] != batch["operation_id"]):
                    raise ValueError("Invalid batch identity")
                ids.add(batch["id"])
                datetime.fromisoformat(batch["created_at"])
                for field, seen in keys.items():
                    values = batch.get(field, [])
                    if (not isinstance(values, list)
                            or any(not isinstance(v, str) or not v for v in values)
                            or len(values) != len(set(values)) or seen.intersection(values)):
                        raise ValueError("Invalid/duplicate idempotency keys")
                    seen.update(values)
                if batch["root"] != str(self.root) or not isinstance(batch["moves"], list):
                    raise ValueError("Invalid batch")
                for move in batch["moves"]:
                    for key in ("id", "source", "destination", "category", "status"):
                        if not isinstance(move[key], str):
                            raise ValueError("Invalid journal move")
                    if move["status"] not in {"pending", "directory_intent", "link_intent",
                                              "unlink_intent", "completed", "failed",
                                              "cancelled", "recovery_conflict", "legacy"}:
                        raise ValueError("Unknown move state")
                    if move["status"] in {"link_intent", "unlink_intent", "completed"}:
                        self._validate_fingerprint(move["fingerprint"])
                    if move.get("undo_status") not in {None, "pending", "directory_intent",
                            "link_intent", "unlink_intent", "undone", "conflict"}:
                        raise ValueError("Unknown undo state")
            legacy = self._read_json(root_fd, self.LEGACY)
            if legacy is not None:
                if not isinstance(legacy, list):
                    raise ValueError("Legacy history must be a list")
                groups = {}
                for record in legacy:
                    op_id = record["operation_id"]
                    if not isinstance(op_id, str) or not op_id:
                        raise ValueError("Invalid legacy operation ID")
                    for field in ("source_path", "destination_path", "category", "timestamp"):
                        if not isinstance(record[field], str) or not record[field]:
                            raise ValueError("Invalid legacy record")
                    datetime.fromisoformat(record["timestamp"])
                    if op_id in ids:
                        continue
                    batch = groups.setdefault(op_id, self.new_batch(op_id))
                    batch["created_at"] = record["timestamp"]
                    batch["moves"].append(dict(id=str(len(batch["moves"])),
                        source=record["source_path"], destination=record["destination_path"],
                        category=record["category"], status="legacy"))
                data["batches"].extend(groups.values())
        except (KeyError, TypeError, ValueError) as exc:
            raise JournalError(f"Invalid journal/history: {exc}") from exc
        changed = False
        for batch in data["batches"]:
            for move in batch["moves"]:
                if move["status"] in {"pending", "directory_intent", "link_intent", "unlink_intent"}:
                    self.recover_move(root_fd, move)
                    changed = True
                if move.get("undo_status") in {"pending", "directory_intent", "link_intent", "unlink_intent"}:
                    self.recover_move(root_fd, move, undo=True)
                    changed = True
            self.summarize(batch)
        if changed:
            self.save(root_fd, data)
        return data

    @staticmethod
    def _validate_snapshot(value):
        if (not isinstance(value, dict) or set(value) != {"size", "mtime_ns", "device", "inode"}
                or any(type(v) is not int for v in value.values())
                or value["size"] < 0 or value["device"] < 0 or value["inode"] < 0):
            raise ValueError("A complete size/mtime_ns/device/inode snapshot is required")

    @classmethod
    def _validate_fingerprint(cls, value):
        cls._validate_snapshot(value["snapshot"])
        if not isinstance(value["sha256"], str) or len(value["sha256"]) != 64:
            raise ValueError("Invalid fingerprint")

    def new_batch(self, operation_id):
        return dict(id=operation_id, operation_id=operation_id, status="pending",
                    created_at=timestamp(), root=str(self.root), moves=[],
                    successful_moves=0, failed_moves=0, errors=[], undo_status="not_started")

    @staticmethod
    def summarize(batch):
        moves = batch["moves"]
        batch["successful_moves"] = sum(m["status"] == "completed" for m in moves)
        batch["failed_moves"] = sum(m["status"] in {"failed", "recovery_conflict"} for m in moves)
        batch["errors"] = [m["error"] for m in moves if m.get("error")]
        batch["errors"].extend(m["undo_error"] for m in moves if m.get("undo_error"))
        if any(m["status"] in {"pending", "directory_intent", "link_intent", "unlink_intent"} for m in moves):
            batch["status"] = "running"
        elif any(m["status"] == "recovery_conflict" for m in moves):
            batch["status"] = "recovery_required"
        elif any(m["status"] == "cancelled" for m in moves):
            batch["status"] = "cancelled"
        elif batch["failed_moves"]:
            batch["status"] = "partial" if batch["successful_moves"] else "failed"
        elif any(m["status"] == "legacy" for m in moves):
            batch["status"] = "legacy"
        else:
            batch["status"] = "completed"
        eligible = [m for m in moves if m["status"] in {"completed", "legacy", "recovery_conflict"}]
        batch["successful_undos"] = sum(m.get("undo_status") == "undone" for m in eligible)
        batch["failed_undos"] = sum(m.get("undo_status") == "conflict" for m in eligible)
        batch["undo_errors"] = [m["undo_error"] for m in moves if m.get("undo_error")]
        if eligible and batch["successful_undos"] == len(eligible):
            batch["undo_status"] = "undone"
        elif batch["failed_undos"]:
            batch["undo_status"] = "partial" if batch["successful_undos"] else "conflict"
        else:
            batch["undo_status"] = "not_started"

    def recover_move(self, root_fd, move, undo=False):
        key = "undo_status" if undo else "status"
        error = "undo_error" if undo else "error"
        source, destination = move["source"], move["destination"]
        if undo:
            source, destination = destination, source
        stage = move[key]
        try:
            src = self.inspect(root_fd, source)
            dst = self.inspect(root_fd, destination)
            fp = move.get("fingerprint")
            if (stage == "unlink_intent" and src is None and dst is not None
                    and self.fingerprint(root_fd, destination) == fp):
                move[key] = "undone" if undo else "completed"
                move.pop(error, None)
                return
            if not undo and stage in {"pending", "directory_intent"}:
                move[key] = "cancelled"
            elif not undo and stage == "link_intent" and dst is None and src == fp["snapshot"]:
                move[key] = "failed"
            else:
                move[key] = "conflict" if undo else "recovery_conflict"
        except (OSError, ValueError, TypeError, KeyError):
            move[key] = "conflict" if undo else "recovery_conflict"
        move[error] = "Interrupted operation; filesystem state requires review (no recovery mutation)"

    def validate_move(self, root_fd, move, undo=False):
        source = self.path(move["destination"] if undo else move["source"])
        destination = self.path(move["source"] if undo else move["destination"])
        if source == destination:
            raise ValueError("Source and destination are unchanged")
        if self.inspect(root_fd, destination) is not None:
            raise ValueError("Destination is occupied; overwrite is forbidden")
        if undo:
            if not move.get("fingerprint"):
                raise ValueError("Legacy history has no verifiable fingerprint; unsafe undo refused")
            fp = self.fingerprint(root_fd, source)
            if fp != move["fingerprint"]:
                raise ValueError("Undo fingerprint differs from the moved file")
        else:
            self._validate_snapshot(move.get("snapshot"))
            fp = self.fingerprint(root_fd, source, move["snapshot"])
        return source, destination, fp

    def transfer(self, root_fd, data, move, undo=False):
        source, destination, fp = self.validate_move(root_fd, move, undo)
        key = "undo_status" if undo else "status"
        move["fingerprint"] = fp

        def intent(stage):
            move[key] = stage
            self.save(root_fd, data)

        with self.parent(root_fd, source) as (src_fd, src_name):
            with self.parent(root_fd, destination, lambda: intent("directory_intent")) as (dst_fd, dst_name):
                if os.fstat(dst_fd).st_dev != fp["snapshot"]["device"]:
                    raise ValueError("Cross-filesystem moves are unsupported")
                # Flush file contents before publishing a durable destination.
                file_fd = os.open(src_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=src_fd)
                try:
                    if snapshot(os.fstat(file_fd)) != fp["snapshot"]:
                        raise ValueError("Source changed before move")
                    os.fsync(file_fd)
                finally:
                    os.close(file_fd)
                intent("link_intent")
                # link(2) is exclusive: an existing destination is NEVER replaced.
                try:
                    os.link(src_name, dst_name, src_dir_fd=src_fd, dst_dir_fd=dst_fd,
                            follow_symlinks=False)
                except OSError:
                    # link(2) reported failure, so there is no owned new name.
                    move[key] = "conflict" if undo else "failed"
                    raise
                os.fsync(dst_fd)
                intent("unlink_intent")
                if (self.fingerprint(root_fd, source) != fp
                        or self.fingerprint(root_fd, destination) != fp):
                    raise ValueError("File changed during move; both names retained")
                # Verify pinned entries as well as their root-relative paths.
                for fd, name in ((src_fd, src_name), (dst_fd, dst_name)):
                    if snapshot(os.stat(name, dir_fd=fd, follow_symlinks=False)) != fp["snapshot"]:
                        raise ValueError("File identity changed during move")
                os.unlink(src_name, dir_fd=src_fd)
                os.fsync(src_fd)
                move[key] = "undone" if undo else "completed"
                move.pop("undo_error" if undo else "error", None)
                self.save(root_fd, data)

    def execute(self, moves, operation_id=None, idempotency_key=None,
                progress_callback=None, cancel_event=None):
        if not isinstance(moves, list):
            raise ValueError("moves must be a list")
        for value in (operation_id, idempotency_key):
            if value is not None and (not isinstance(value, str) or not value):
                raise ValueError("Operation IDs and idempotency keys must be nonempty strings")
        requested = []
        for move in moves:
            item = dict(id=str(move["id"]), source=str(move["source"]),
                        destination=str(move["destination"]), category=category_value(move["category"]),
                        snapshot=copy.deepcopy(move.get("snapshot")), status="pending")
            requested.append(item)
        signature = hashlib.sha256(json.dumps(requested, sort_keys=True, allow_nan=False).encode()).hexdigest()
        with self.locked() as root_fd:
            data = self.load(root_fd)
            matches = [b for b in data["batches"]
                       if (operation_id is not None and b["id"] == operation_id)
                       or (idempotency_key is not None and idempotency_key in b.get("apply_keys", []))]
            if len(matches) > 1:
                raise ValueError("Operation ID and idempotency key identify different batches")
            if matches:
                previous = matches[0]
                if previous.get("request_hash") != signature:
                    raise ValueError("Operation/idempotency key already used for different moves")
                if idempotency_key and idempotency_key not in previous["apply_keys"]:
                    previous["apply_keys"].append(idempotency_key)
                    self.save(root_fd, data)
                return copy.deepcopy(previous)
            batch = self.new_batch(operation_id or str(uuid.uuid4()))
            batch.update(moves=requested, request_hash=signature,
                         apply_keys=[idempotency_key] if idempotency_key else [])
            sources, destinations, ids = {}, {}, {}
            for move in requested:
                try:
                    move["source"] = str(self.path(move["source"]))
                    move["destination"] = str(self.path(move["destination"]))
                    sources.setdefault(move["source"], []).append(move)
                    destinations.setdefault(move["destination"], []).append(move)
                    ids.setdefault(move["id"], []).append(move)
                    self.validate_move(root_fd, move)
                except (OSError, ValueError) as exc:
                    move.update(status="failed", error=str(exc))
            for group in list(sources.values()) + list(destinations.values()) + list(ids.values()):
                if len(group) > 1:
                    for move in group:
                        move.update(status="failed", error="Duplicate source, destination or move ID")
            for path in sources.keys() & destinations.keys():
                for move in sources[path] + destinations[path]:
                    move.update(status="failed", error="Overlapping source/destination plans are forbidden")
            data["batches"].append(batch)
            self.save(root_fd, data)
            for index, move in enumerate(requested):
                cancelled = cancel_event is not None and cancel_event.is_set()
                if move["status"] == "pending" and cancelled:
                    # Nothing on disk changes, and recovery also reads pending
                    # as cancelled, so the save after the loop covers them all.
                    move.update(status="cancelled", error="Cancelled before move")
                elif move["status"] == "pending":
                    try:
                        self.transfer(root_fd, data, move)
                    except JournalError:
                        raise
                    except (OSError, ValueError) as exc:
                        if move["status"] in {"link_intent", "unlink_intent"}:
                            self.recover_move(root_fd, move)
                        else:
                            move["status"] = "failed"
                        move["error"] = str(exc)
                    self.save(root_fd, data)
                if not cancelled:
                    self.summarize(batch)
                if progress_callback is not None:
                    # Match the scanner's (current, total) callback convention.
                    # A broken observer cannot leave a safe batch half-applied.
                    try:
                        progress_callback(index + 1, len(requested))
                    except Exception:
                        pass
            self.summarize(batch)
            self.save(root_fd, data)
            return copy.deepcopy(batch)

    def list_batches(self):
        with self.locked() as root_fd:
            return copy.deepcopy(list(reversed(self.load(root_fd)["batches"])))

    @staticmethod
    def find_batch(data, operation_id):
        for batch in data["batches"]:
            if batch["id"] == operation_id:
                return batch
        raise ValueError(f"Operation {operation_id} not found")

    def preview(self, root_fd, batch):
        result = dict(operation_id=batch["id"], ready=[], conflicts=[], already_undone=[])
        for move in reversed(batch["moves"]):
            if move.get("undo_status") == "undone":
                result["already_undone"].append(copy.deepcopy(move))
            elif move["status"] in {"completed", "legacy"}:
                try:
                    self.validate_move(root_fd, move, undo=True)
                    result["ready"].append(copy.deepcopy(move))
                except (OSError, ValueError) as exc:
                    result["conflicts"].append(dict(source=move["source"],
                        destination=move["destination"], error=str(exc)))
            elif move["status"] == "recovery_conflict":
                result["conflicts"].append(dict(source=move["source"],
                    destination=move["destination"], error=move["error"]))
        return result

    def preview_undo(self, operation_id):
        with self.locked() as root_fd:
            data = self.load(root_fd)
            return self.preview(root_fd, self.find_batch(data, operation_id))

    def undo(self, operation_id, idempotency_key=None):
        if idempotency_key is not None and (not isinstance(idempotency_key, str) or not idempotency_key):
            raise ValueError("Idempotency key must be a nonempty string")
        with self.locked() as root_fd:
            data = self.load(root_fd)
            batch = self.find_batch(data, operation_id)
            for other in data["batches"]:
                if idempotency_key is not None and idempotency_key in other.get("undo_keys", []):
                    if other is not batch:
                        raise ValueError("Undo idempotency key belongs to another operation")
                    return copy.deepcopy(batch)
            if idempotency_key is not None:
                batch.setdefault("undo_keys", []).append(idempotency_key)
            self.save(root_fd, data)
            for move in reversed(batch["moves"]):
                if move["status"] == "recovery_conflict":
                    move.update(undo_status="conflict",
                                undo_error="Cannot undo an unresolved interrupted move; manual review required")
                    continue
                if move["status"] not in {"completed", "legacy"} or move.get("undo_status") == "undone":
                    continue
                try:
                    self.transfer(root_fd, data, move, undo=True)
                except JournalError:
                    raise
                except (OSError, ValueError) as exc:
                    if move.get("undo_status") in {"link_intent", "unlink_intent"}:
                        self.recover_move(root_fd, move, undo=True)
                    else:
                        move["undo_status"] = "conflict"
                    move["undo_error"] = str(exc)
                self.save(root_fd, data)
            self.summarize(batch)
            self.save(root_fd, data)
            return copy.deepcopy(batch)

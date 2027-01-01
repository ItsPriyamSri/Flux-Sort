"""Win32 handle adapter for OperationStore's shared journal state machine.

Directory handles pin the entire ancestry (no delete sharing); sources are held
read-only with DELETE access and no write/delete sharing through native rename.
There is no copy/delete or cross-volume fallback. Reparse points, device paths,
ADS and ambiguous DOS names are deliberately unsupported.

Journal contents are flushed before atomic replacement. Windows has no ordinary
unprivileged directory-fsync equivalent: sudden power-loss durability of rename
metadata depends on the filesystem/storage, unlike POSIX directory fsync. ACLs
are inherited, not emulated with chmod; FAT does not provide private permissions.
Verified recovery/undo needs stable file IDs: filesystems that change IDs on
rename (notably FAT) can leave a moved file as a recovery conflict, never trigger
an unsafe copy-back. Network filesystems must implement the requested sharing,
locking and rename primitives; failures have no weaker fallback. Read-only,
DELETE-access source handles cannot be used to force a data-buffer flush.
The lock serializes cooperating FluxSort processes, not arbitrary metadata editors.
"""

import ctypes
import hashlib
import json
import os
import stat
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .operation_store import JournalError, OperationStore, snapshot


# Importing this module on POSIX is harmless (including test collection).
if os.name == "nt":
    import msvcrt
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _FileInfo(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD),
                    ("creation", wintypes.FILETIME),
                    ("access", wintypes.FILETIME),
                    ("write", wintypes.FILETIME),
                    ("volume", wintypes.DWORD),
                    ("size_high", wintypes.DWORD), ("size_low", wintypes.DWORD),
                    ("links", wintypes.DWORD),
                    ("index_high", wintypes.DWORD), ("index_low", wintypes.DWORD)]

    class _BasicInfo(ctypes.Structure):
        _fields_ = [("creation", ctypes.c_longlong), ("access", ctypes.c_longlong),
                    ("write", ctypes.c_longlong), ("change", ctypes.c_longlong),
                    ("attributes", wintypes.DWORD)]

    class _RenameInfo(ctypes.Structure):
        _fields_ = [("replace", wintypes.BOOLEAN), ("root", wintypes.HANDLE),
                    ("length", wintypes.DWORD), ("name", wintypes.WCHAR * 1)]

    class _Overlapped(ctypes.Structure):
        _fields_ = [("internal", ctypes.c_size_t), ("internal_high", ctypes.c_size_t),
                    ("offset", wintypes.DWORD), ("offset_high", wintypes.DWORD),
                    ("event", wintypes.HANDLE)]

    def _bind(name, result, *args):
        function = getattr(_kernel32, name)
        function.restype = result
        function.argtypes = args
        return function

    _create_file = _bind("CreateFileW", wintypes.HANDLE, wintypes.LPCWSTR,
                         wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                         wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    _close_handle = _bind("CloseHandle", wintypes.BOOL, wintypes.HANDLE)
    _file_type = _bind("GetFileType", wintypes.DWORD, wintypes.HANDLE)
    _file_info = _bind("GetFileInformationByHandle", wintypes.BOOL,
                       wintypes.HANDLE, ctypes.POINTER(_FileInfo))
    _get_info = _bind("GetFileInformationByHandleEx", wintypes.BOOL,
                      wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _set_info = _bind("SetFileInformationByHandle", wintypes.BOOL,
                      wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _lock_file = _bind("LockFileEx", wintypes.BOOL, wintypes.HANDLE,
                       wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                       wintypes.DWORD, ctypes.POINTER(_Overlapped))
    _unlock_file = _bind("UnlockFileEx", wintypes.BOOL, wintypes.HANDLE,
                         wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                         ctypes.POINTER(_Overlapped))


_READ = 0x80000000
_WRITE = 0x40000000
_DELETE = 0x00010000
# READ_ATTRIBUTES alone does not participate in Windows share-access checks.
# Include FILE_LIST_DIRECTORY so omitting SHARE_DELETE really pins directories.
# FILE_TRAVERSE lets the kernel resolve a relative rename through this handle.
_DIRECTORY_READ = 0x80 | 0x1 | 0x20
_SHARE_READ = 1
_SHARE_WRITE = 2
# A rename re-opens the target directory internally with FILE_WRITE_DATA, so
# the root handle must grant write sharing. Delete sharing stays forbidden:
# that omission is what pins the directory against rename/delete by others.
_DIRECTORY_SHARE = _SHARE_READ | _SHARE_WRITE
_OPEN_EXISTING = 3
_OPEN_ALWAYS = 4
_CREATE_NEW = 1
_BACKUP_SEMANTICS = 0x02000000
_OPEN_REPARSE_POINT = 0x00200000
_DIRECTORY = 0x10
_REPARSE_POINT = 0x400
_CHUNK = 1024 * 1024


def _native(path):
    """Use extended absolute paths only after rejecting Win32 name aliases."""
    value = str(path)
    if value.startswith("\\\\"):
        return "\\\\?\\UNC\\" + value[2:]
    return "\\\\?\\" + value


def _check(result):
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    return result


class _Handle:
    def __init__(self, value, path):
        self.value = value
        self.path = path
        self.fd = None
        self.ancestors = []

    def fileno(self):
        if self.fd is None:
            # Transfer ownership to the CRT, never close both fd and HANDLE.
            self.fd = msvcrt.open_osfhandle(self.value, os.O_RDONLY | os.O_BINARY)
        return self.fd

    def close(self):
        try:
            if self.value is not None:
                if self.fd is None:
                    _close_handle(self.value)
                else:
                    os.close(self.fd)
                self.value = None
        finally:
            for ancestor in reversed(self.ancestors):
                ancestor.close()
            self.ancestors.clear()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _info(handle):
    info = _FileInfo()
    _check(_file_info(handle.value, ctypes.byref(info)))
    return info


def _open(path, access=_READ, share=_SHARE_READ, disposition=_OPEN_EXISTING,
          directory=False, metadata=False):
    value = _create_file(_native(path), access, share, None, disposition,
                         _BACKUP_SEMANTICS | _OPEN_REPARSE_POINT, None)
    if value == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    handle = _Handle(value, path)
    try:
        info = _info(handle)
        if (_file_type(value) != 1 or info.attributes & _REPARSE_POINT
                or bool(info.attributes & _DIRECTORY) != directory):
            raise OSError("Reparse points, junctions and non-regular entries are forbidden")
        if metadata and info.links != 1:
            raise JournalError("Unsafe metadata file: multiple hard links")
        return handle
    except BaseException:
        handle.close()
        raise


def _state(handle):
    # CPython's fstat on a CRT-owned Win32 handle supplies the same volume/file
    # identity as pathlib.stat (including 128-bit IDs on supported Python/FS).
    info = os.fstat(handle.fileno())
    if not stat.S_ISREG(info.st_mode) or _info(handle).attributes & _REPARSE_POINT:
        raise ValueError("Not a regular file")
    basic = _BasicInfo()
    _check(_get_info(handle.value, 0, ctypes.byref(basic), ctypes.sizeof(basic)))
    # Windows st_ctime may mean creation time; use actual ChangeTime as well.
    return snapshot(info), basic.change


def _fingerprint(handle, expected=None):
    before, change = _state(handle)
    if expected is not None and before != expected:
        raise ValueError("Source snapshot is stale")
    fd = handle.fileno()
    os.lseek(fd, 0, os.SEEK_SET)
    digest = hashlib.sha256()
    while True:
        block = os.read(fd, _CHUNK)
        if not block:
            break
        digest.update(block)
    if _state(handle) != (before, change):
        raise ValueError("File changed while reading")
    return dict(snapshot=before, sha256=digest.hexdigest())


def _rename_impl(handle, parent, name, replace):
    # Rename by full destination path with a NULL root. A relative open through
    # RootDirectory is rejected here (ERROR_INVALID_PARAMETER); the kernel opens
    # the destination directory itself with FILE_ADD_FILE, which the pinned root
    # grants via FILE_SHARE_WRITE (delete sharing stays forbidden).
    encoded = _native(parent.path / name).encode("utf-16-le")
    # Room for a trailing NUL; FileNameLength excludes it.
    size = max(ctypes.sizeof(_RenameInfo), _RenameInfo.name.offset + len(encoded) + 2)
    buffer = ctypes.create_string_buffer(size)
    info = _RenameInfo.from_buffer(buffer)
    info.replace = replace
    info.root = 0
    info.length = len(encoded)  # bytes, not Python code points (non-BMP names).
    ctypes.memmove(ctypes.addressof(buffer) + _RenameInfo.name.offset, encoded, len(encoded))
    _check(_set_info(handle.value, 3, buffer, size))  # FileRenameInfo


def _rename(handle, parent, name):
    """Rename the owned source handle; the kernel arbitrates no-clobber."""
    _rename_impl(handle, parent, name, replace=False)


def _publish(handle, parent, name):
    """Atomically replace a journal entry under the delete-pinned root."""
    _rename_impl(handle, parent, name, replace=True)


class WindowsOperationStore(OperationStore):
    """Windows I/O primitives; execute/load/recovery/undo remain shared."""

    def __init__(self, root):
        if os.name != "nt":
            raise OSError("WindowsOperationStore requires Windows")
        self._validate_names(Path(root))
        super().__init__(root)
        self._validate_names(self.root)

    @staticmethod
    def _validate_names(path):
        text = str(path)
        if text.startswith(("\\\\?\\", "\\\\.\\", "\\??\\")):
            raise ValueError("Device/extended namespace paths are forbidden")
        for part in path.parts[1:] if path.anchor else path.parts:
            stem = part.split(".", 1)[0].upper()
            reserved = stem in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
            reserved |= (len(stem) == 4 and stem[:3] in {"COM", "LPT"}
                         and stem[3] in "123456789¹²³")
            if (part in {".", ".."} or part.endswith((".", " ")) or reserved
                    or any(c in '<>:"|?*~' or ord(c) < 32 for c in part)):
                raise ValueError("Ambiguous DOS names, short aliases and alternate streams are forbidden")

    def path(self, value):
        self._validate_names(Path(value))
        path = super().path(value)
        self._validate_names(path)
        if path.relative_to(self.root).parts[0].casefold().startswith(".fluxsort"):
            raise ValueError("FluxSort metadata paths are reserved")
        return path

    def _open_root(self):
        handles = []
        try:
            path = Path(self.root.anchor)
            handles.append(_open(path, access=_DIRECTORY_READ, share=_DIRECTORY_SHARE, directory=True))
            for part in self.root.parts[1:]:
                path = path / part
                handles.append(_open(path, access=_DIRECTORY_READ, share=_DIRECTORY_SHARE, directory=True))
            root = handles.pop()
            root.ancestors = handles
            return root
        except BaseException:
            for handle in reversed(handles):
                handle.close()
            raise

    @contextmanager
    def opened_root(self):
        with self._open_root() as root:
            yield root

    @contextmanager
    def locked(self):
        with self.opened_root() as root:
            try:
                lock = _open(root.path / self.LOCK, access=_READ | _WRITE,
                             share=_SHARE_READ | _SHARE_WRITE,
                             disposition=_OPEN_ALWAYS, metadata=True)
            except (OSError, ValueError) as exc:
                raise JournalError(f"Cannot open lock: {exc}") from exc
            with lock:
                overlapped = _Overlapped()
                # Blocking exclusive byte-range lock. All waiters share the same
                # persistent inode; no FILE_SHARE_DELETE, no unlink on release.
                _check(_lock_file(lock.value, 2, 0, 1, 0, ctypes.byref(overlapped)))
                try:
                    if _info(lock).links != 1:
                        raise JournalError("Unsafe lock file")
                    yield root
                finally:
                    _check(_unlock_file(lock.value, 0, 1, 0, ctypes.byref(overlapped)))

    @contextmanager
    def parent(self, root_fd, path, create=None):
        parts = self.path(path).relative_to(self.root).parts
        with ExitStack() as stack:
            parent = root_fd
            for part in parts[:-1]:
                child_path = parent.path / part
                try:
                    child = _open(child_path, access=_DIRECTORY_READ, share=_DIRECTORY_SHARE, directory=True)
                except FileNotFoundError:
                    if create is None:
                        raise
                    create()  # Flush directory_intent before every mkdir.
                    os.mkdir(_native(child_path))
                    child = _open(child_path, access=_DIRECTORY_READ, share=_DIRECTORY_SHARE, directory=True)
                parent = stack.enter_context(child)
            yield parent, parts[-1]

    def inspect(self, root_fd, path):
        try:
            with self.parent(root_fd, path) as (parent, name):
                with _open(parent.path / name) as handle:
                    return _state(handle)[0]
        except FileNotFoundError:
            return None

    def fingerprint(self, root_fd, path, expected=None):
        with self.parent(root_fd, path) as (parent, name):
            with _open(parent.path / name) as handle:
                return _fingerprint(handle, expected)

    def _read_metadata(self, root_fd, name):
        try:
            with _open(root_fd.path / name, metadata=True) as handle:
                before = _state(handle)
                chunks = []
                while True:
                    block = os.read(handle.fileno(), _CHUNK)
                    if not block:
                        break
                    chunks.append(block)
                if _state(handle) != before or _info(handle).links != 1:
                    raise ValueError("Metadata changed while reading")
                return b"".join(chunks)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            raise JournalError(f"Cannot read {name}: {exc}") from exc

    @contextmanager
    def _new_log(self, root_fd):
        with _open(root_fd.path / self.LOG, access=_READ | _WRITE,
                   disposition=_CREATE_NEW, metadata=True) as handle:
            # Use a writable CRT descriptor for the exclusively created file.
            handle.fd = msvcrt.open_osfhandle(handle.value, os.O_RDWR | os.O_BINARY)
            yield handle.fd

    def _unlink_log(self, root_fd):
        os.unlink(_native(root_fd.path / self.LOG))

    def save(self, root_fd, data):
        temporary = root_fd.path / f".fluxsort-journal-{uuid.uuid4().hex}.tmp"
        created = False
        try:
            # Never write through a metadata entry, even a hard link. Replacement
            # replaces the directory entry itself, not any symlink target.
            self._read_json(root_fd, self.JOURNAL)
            payload = json.dumps(data, allow_nan=False).encode("utf-8")
            with _open(temporary, access=_READ | _WRITE | _DELETE,
                       disposition=_CREATE_NEW, metadata=True) as handle:
                created = True
                # Use a writable CRT descriptor for the exclusively created file.
                handle.fd = msvcrt.open_osfhandle(handle.value, os.O_RDWR | os.O_BINARY)
                offset = 0
                while offset < len(payload):
                    written = os.write(handle.fd, payload[offset:offset + _CHUNK])
                    if not written:
                        raise OSError("Short journal write")
                    offset += written
                os.fsync(handle.fd)
                # MoveFileExW (os.replace) would hit a sharing violation on the
                # delete-pinned root handle; publish via the native rename instead.
                _publish(handle, root_fd, self.JOURNAL)
        except (OSError, ValueError, TypeError) as exc:
            raise JournalError(f"Journal write failed: {exc}") from exc
        finally:
            if created:
                try:
                    os.unlink(_native(temporary))
                except OSError:
                    pass  # Cleanup must not mask a persistence failure.

    def transfer(self, root_fd, data, move, undo=False):
        source, destination, fp = self.validate_move(root_fd, move, undo)
        key = "undo_status" if undo else "status"
        move["fingerprint"] = fp

        def intent(stage):
            move[key] = stage
            self.record(root_fd, data, move)

        with self.parent(root_fd, source) as (src_parent, src_name):
            # This single handle owns both the bytes we verify and the object
            # we rename. Existing writers cause a sharing violation, not a race.
            with _open(src_parent.path / src_name, access=_READ | _DELETE) as handle:
                # The contents are read again below, just before the rename.
                if _state(handle)[0] != fp["snapshot"]:
                    raise ValueError("Source changed before move")
                with self.parent(root_fd, destination, lambda: intent("directory_intent")) as (dst_parent, dst_name):
                    if os.fstat(dst_parent.fileno()).st_dev != fp["snapshot"]["device"]:
                        raise ValueError("Cross-filesystem moves are unsupported")
                    intent("unlink_intent")
                    # Detect even same-size/mtime changes through old mappings
                    # during journal I/O. No pathname reopen of the source.
                    if _fingerprint(handle, fp["snapshot"]) != fp:
                        raise ValueError("Source changed before rename")
                    try:
                        _rename(handle, dst_parent, dst_name)
                    except OSError:
                        move[key] = "conflict" if undo else "failed"
                        raise  # Never copy across volumes or replace an occupant.
                    if _fingerprint(handle, fp["snapshot"]) != fp:
                        raise ValueError("File changed during rename")
                    move[key] = "undone" if undo else "completed"
                    move.pop("undo_error" if undo else "error", None)
                    self.record(root_fd, data, move, durable=False)

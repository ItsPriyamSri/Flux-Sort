"""Local, bounded file classification; confidence is a heuristic, not a probability."""

import fnmatch
import hashlib
import os
from pathlib import Path
import stat

from .file_detector import FileCategory, FileTypeDetector


CATEGORIES = [category.value for category in FileCategory]
_DETECTOR = FileTypeDetector()
HEADER_LIMIT = 4096
_SIGNATURE_CATEGORIES = {
    "PNG": FileCategory.IMAGES, "JPEG": FileCategory.IMAGES,
    "GIF": FileCategory.IMAGES, "PDF": FileCategory.DOCUMENTS,
    "ZIP": FileCategory.ARCHIVES, "GZIP": FileCategory.ARCHIVES,
    "7ZIP": FileCategory.ARCHIVES, "RAR": FileCategory.ARCHIVES,
    "FLAC": FileCategory.AUDIO, "WAV": FileCategory.AUDIO,
    "MP3": FileCategory.AUDIO, "MP4": FileCategory.VIDEOS,
    "SQLite": FileCategory.DATA, "ELF": FileCategory.SYSTEM,
    "PE": FileCategory.SYSTEM,
}
SIGNATURES = list(_SIGNATURE_CATEGORIES)
_ZIP_CONTAINERS = {
    ".docx", ".xlsx", ".pptx", ".epub", ".apk", ".aab", ".ipa",
    ".odt", ".ods", ".odp", ".pages",
}
_EXPECTED = {
    ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".gif": "GIF",
    ".pdf": "PDF", ".zip": "ZIP", ".gz": "GZIP", ".tar.gz": "GZIP",
    ".7z": "7ZIP", ".rar": "RAR", ".flac": "FLAC", ".wav": "WAV",
    ".mp3": "MP3", ".mp4": "MP4", ".m4v": "MP4",
    ".sqlite": "SQLite", ".sqlite3": "SQLite", ".exe": "PE", ".dll": "PE",
    **{extension: "ZIP" for extension in _ZIP_CONTAINERS},
}
_SIMPLE = {
    FileCategory.EBOOKS: "Documents",
    FileCategory.WEB: "Code",
    FileCategory.DATA: "Code",
    **{category: category.value for category in (
        FileCategory.DOCUMENTS, FileCategory.IMAGES, FileCategory.VIDEOS,
        FileCategory.AUDIO, FileCategory.ARCHIVES, FileCategory.CODE,
    )},
}


class _UnsafeFile(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


class _WindowsFiles:
    # Attribute-only opens do not participate in Windows sharing locks.
    PIN_ACCESS = 0x81
    GENERIC_READ = 0x80000000
    REPARSE_POINT = 0x400
    DIRECTORY = 0x10

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class FileInfo(ctypes.Structure):
            _fields_ = [
                ("attributes", wintypes.DWORD),
                ("created", wintypes.FILETIME), ("accessed", wintypes.FILETIME),
                ("modified", wintypes.FILETIME), ("volume", wintypes.DWORD),
                ("size_high", wintypes.DWORD), ("size_low", wintypes.DWORD),
                ("links", wintypes.DWORD), ("index_high", wintypes.DWORD),
                ("index_low", wintypes.DWORD),
            ]

        self.ctypes, self.FileInfo = ctypes, FileInfo
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        declarations = {
            "CreateFileW": ([wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                             wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                             wintypes.HANDLE], wintypes.HANDLE),
            "GetFileInformationByHandle": ([wintypes.HANDLE, ctypes.POINTER(FileInfo)], wintypes.BOOL),
            "GetFileType": ([wintypes.HANDLE], wintypes.DWORD),
            "CloseHandle": ([wintypes.HANDLE], wintypes.BOOL),
            "GetFinalPathNameByHandleW": ([wintypes.HANDLE, wintypes.LPWSTR,
                                           wintypes.DWORD, wintypes.DWORD], wintypes.DWORD),
            "GetDriveTypeW": ([wintypes.LPCWSTR], wintypes.UINT),
            "QueryDosDeviceW": ([wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD], wintypes.DWORD),
        }
        for name, (args, result) in declarations.items():
            function = getattr(self.api, name)
            function.argtypes, function.restype = args, result

    def check_drive(self, drive):
        if self.api.GetDriveTypeW(drive + "\\") not in (2, 3, 6):
            raise _UnsafeFile("unsafe_path", "Only local disk paths can be inspected.")
        target = self.ctypes.create_unicode_buffer(32768)
        if not self.api.QueryDosDeviceW(drive, target, len(target)):
            raise self.ctypes.WinError(self.ctypes.get_last_error())
        # SUBST aliases could hide unchecked parent reparse points.
        if (not target.value.startswith("\\Device\\")
                or "\\" in target.value[len("\\Device\\"):]):
            raise _UnsafeFile("unsafe_path", "Redirected drives cannot be safely inspected.")
        # Open the captured device, not a drive letter that could be remapped.
        return "\\\\?\\GLOBALROOT" + target.value + "\\"

    def volume_root(self, handle):
        buffer = self.ctypes.create_unicode_buffer(32768)
        length = self.api.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 1)
        if not length:
            raise self.ctypes.WinError(self.ctypes.get_last_error())
        root = buffer.value
        # A volume GUID avoids drive-letter remapping during the walk.
        if (length >= len(buffer) or not root.startswith("\\\\?\\Volume{")
                or not root.endswith("}\\") or "\\" in root[4:-1]):
            raise _UnsafeFile("unsafe_path", "Drive does not identify a local volume root.")
        return root

    def open(self, path, access):
        # Denying write/delete sharing pins ancestors and blocks reparse mutation.
        handle = self.api.CreateFileW(str(path), access, 1, None, 3,
                                      0x00200000 | 0x02000000, None)
        if handle == self.ctypes.c_void_p(-1).value:
            raise self.ctypes.WinError(self.ctypes.get_last_error())
        return handle

    def info(self, handle, directory):
        info = self.FileInfo()
        if not self.api.GetFileInformationByHandle(handle, self.ctypes.byref(info)):
            raise self.ctypes.WinError(self.ctypes.get_last_error())
        if info.attributes & self.REPARSE_POINT:
            raise _UnsafeFile("symlink", "Reparse point not followed.")
        if (self.api.GetFileType(handle) != 1 or info.attributes & 0x40
                or bool(info.attributes & self.DIRECTORY) != directory):
            raise _UnsafeFile("nonregular", "Nonregular path not inspected.")
        return info

    def close(self, handle):
        self.api.CloseHandle(handle)


def _read_header_windows(path, evidence):
    import msvcrt

    # Reject namespace aliases and streams before Win32 can reinterpret them.
    absolute = path.absolute()
    drive = absolute.drive
    if (len(drive) != 2 or drive[0] not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
            or drive[1] != ":" or not absolute.root or ".." in path.parts):
        raise _UnsafeFile("unsafe_path", "Only ordinary local drive paths can be inspected.")
    devices = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    devices.update(prefix + digit for prefix in ("COM", "LPT") for digit in "123456789¹²³")
    for part in absolute.parts[1:]:
        if (part.endswith((".", " ")) or any(char in part for char in ':<>"|?*\x00')
                or part.split(".", 1)[0].rstrip(" ").upper() in devices):
            raise _UnsafeFile("unsafe_path", "Ambiguous Windows path not inspected.")
    files = _WindowsFiles()
    current = files.check_drive(drive)
    handles = []
    try:
        parent = files.open(current, files.PIN_ACCESS)
        handles.append(parent)
        files.info(parent, directory=True)
        current = files.volume_root(parent)
        for part in absolute.parts[1:-1]:
            current = current.rstrip("\\") + "\\" + part
            parent = files.open(current, files.PIN_ACCESS)
            handles.append(parent)
            files.info(parent, directory=True)
        filename = current.rstrip("\\") + "\\" + absolute.name if absolute.name else current
        # A metadata handle prevents replacement between validation and reading.
        metadata = files.open(filename, files.PIN_ACCESS)
        handles.append(metadata)
        before = files.info(metadata, directory=False)
        handle = files.open(filename, files.GENERIC_READ)
        handles.append(handle)
        opened = files.info(handle, directory=False)
        if ((before.volume, before.index_high, before.index_low)
                != (opened.volume, opened.index_high, opened.index_low)):
            raise _UnsafeFile("file_changed", "File changed during inspection.")
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        handles.pop()  # The descriptor now owns the handle.
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise _UnsafeFile("nonregular", "Nonregular file not inspected.")
            evidence.update(size=info.st_size, modified=info.st_mtime)
            return os.read(fd, HEADER_LIMIT)
        finally:
            os.close(fd)
    finally:
        for handle in reversed(handles):
            files.close(handle)


def _read_header(path, evidence):
    if os.name == "nt":
        return _read_header_windows(path, evidence)
    # A stat/open fallback would follow links swapped in between the calls.
    if not (hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")
            and os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd):
        raise _UnsafeFile("unsafe_path", "Safe no-follow inspection is unavailable.")
    absolute = path.absolute()  # Do not resolve symlinks (including parent links).
    parent = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in absolute.parts[1:-1]:
            info = os.stat(part, dir_fd=parent, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                raise _UnsafeFile("symlink", "A parent directory is a symlink; not followed.")
            next_parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                  dir_fd=parent)
            os.close(parent)
            parent = next_parent
        name = absolute.name or "."
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        evidence.update(size=info.st_size, modified=info.st_mtime)
        if stat.S_ISLNK(info.st_mode):
            raise _UnsafeFile("symlink", "Symlink not followed.")
        if not stat.S_ISREG(info.st_mode):
            raise _UnsafeFile("nonregular", "Nonregular file not inspected.")
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            opened = os.fstat(fd)
            if (not stat.S_ISREG(opened.st_mode)
                    or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino)):
                raise _UnsafeFile("file_changed", "File changed during inspection.")
            evidence.update(size=opened.st_size, modified=opened.st_mtime)
            return os.read(fd, HEADER_LIMIT)
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def _mp3_frame_length(header):
    if len(header) < 4 or header[0] != 0xff or header[1] & 0xe0 != 0xe0:
        return None
    version, layer = (header[1] >> 3) & 3, (header[1] >> 1) & 3
    bitrate, rate = header[2] >> 4, (header[2] >> 2) & 3
    if version == 1 or layer != 1 or bitrate in (0, 15) or rate == 3:
        return None
    rates = (44100, 48000, 32000)
    bitrates = ((0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
                if version == 3 else (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160))
    sample_rate = rates[rate] // {3: 1, 2: 2, 0: 4}[version]
    return (144 if version == 3 else 72) * bitrates[bitrate] * 1000 // sample_rate + ((header[2] >> 1) & 1)


def _signature(header):
    for label, prefixes in (
        ("PNG", (b"\x89PNG\r\n\x1a\n",)),
        ("JPEG", (b"\xff\xd8\xff",)),
        ("GIF", (b"GIF87a", b"GIF89a")),
        ("ZIP", (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")),
        ("7ZIP", (b"7z\xbc\xaf\x27\x1c",)),
        ("RAR", (b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00")),
        ("FLAC", (b"fLaC",)),
        ("SQLite", (b"SQLite format 3\x00",)),
    ):
        if header.startswith(prefixes):
            return label
    if (len(header) >= 8 and header[:5] == b"%PDF-"
            and header[5:6] in (b"1", b"2") and header[6:7] == b"."
            and header[7:8] in b"0123456789"):
        return "PDF"
    if (len(header) >= 10 and header[:3] == b"\x1f\x8b\x08"
            and not header[3] & 0xe0):
        return "GZIP"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE":
        return "WAV"
    if (len(header) >= 10 and header[:3] == b"ID3" and header[3] in (2, 3, 4)
            and header[4] != 0xff and all(byte < 128 for byte in header[6:10])):
        return "MP3"
    frame_length = _mp3_frame_length(header)
    if frame_length and _mp3_frame_length(header[frame_length:frame_length + 4]):
        return "MP3"
    if (len(header) >= 16 and header[4:8] == b"ftyp"
            and int.from_bytes(header[:4], "big") >= 16
            and header[8:12] in (b"isom", b"iso2", b"mp41", b"mp42", b"avc1", b"M4V ", b"MSNV")):
        return "MP4"
    if (len(header) >= 16 and header[:4] == b"\x7fELF"
            and header[4] in (1, 2) and header[5] in (1, 2) and header[6] == 1):
        return "ELF"
    if len(header) >= 64 and header[:2] == b"MZ":
        offset = int.from_bytes(header[60:64], "little")
        if 64 <= offset <= len(header) - 4 and header[offset:offset + 4] == b"PE\x00\x00":
            return "PE"
    return None


def _matches(rule, path, extension, signature):
    """Use case-insensitive globs to keep rules portable."""
    if not rule.get("enabled", True):
        return False
    pattern = rule.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        return False
    kind = rule.get("kind")
    pattern = pattern.casefold()
    if kind == "extension":
        if not pattern.startswith((".", "*", "?", "[")):
            pattern = "." + pattern
        return bool(extension) and fnmatch.fnmatchcase(extension, pattern)
    if kind == "filename":
        return fnmatch.fnmatchcase(path.name.casefold(), pattern)
    if kind == "signature":
        return signature is not None and fnmatch.fnmatchcase(signature.casefold(), pattern)
    return False


def classify_file(path: Path, preset: str = "simple", rules: list[dict] | None = None) -> dict:
    """Require safe local evidence before applying classification rules."""
    if preset not in ("simple", "detailed"):
        raise ValueError("preset must be 'simple' or 'detailed'")
    path = Path(path)
    extension = next((ext for ext in sorted(_DETECTOR.extension_map, key=len, reverse=True)
                      if path.name.lower().endswith(ext)), path.suffix.lower())
    category = _DETECTOR.detect_file_category(path)
    known = category != FileCategory.MISCELLANEOUS
    evidence = {"extension": extension, "signature": None, "size": None,
                "modified": None, "mismatch": False}
    result = {"category": "Other" if preset == "simple" else FileCategory.MISCELLANEOUS.value,
              "confidence": 0.0, "reason": "", "reason_codes": [],
              "evidence": evidence, "review_required": True}
    try:
        header = _read_header(path, evidence)
    except _UnsafeFile as exc:
        result.update(reason=str(exc), reason_codes=[exc.code])
        return result
    except OSError:
        result.update(reason="File metadata or header could not be read.", reason_codes=["unreadable"])
        return result

    evidence['header_sha256'] = hashlib.sha256(header).hexdigest()
    signature = evidence["signature"] = _signature(header)
    signature_category = _SIGNATURE_CATEGORIES.get(signature)
    container = signature == "ZIP" and extension in _ZIP_CONTAINERS
    mismatch = bool(signature and known and not container and (
        signature_category != category or (extension in _EXPECTED and _EXPECTED[extension] != signature)))
    evidence["mismatch"] = mismatch
    codes, reasons = [], []
    if mismatch:
        confidence = 0.35
        codes.append("signature_mismatch")
        reasons.append(f"Extension {extension} conflicts with the {signature} header; review required.")
        evidence["extension_category"] = category.value
        evidence["signature_category"] = signature_category.value
    elif signature and known:
        confidence = 0.85 if container else 0.95
        codes.append("container_compatible" if container else "signature_agreement")
        reasons.append(f"{signature} header is compatible with {extension}." if container
                       else f"{signature} header agrees with the extension category.")
        if container:
            reasons.append("Container contents were not inspected; subtype is extension-based.")
    elif signature:
        category, confidence = signature_category, 0.85
        codes.append("signature_detected")
        reasons.append(f"Recognized {signature} header; extension is unknown.")
    elif known:
        confidence = 0.60
        codes.append("extension_only")
        reasons.append(f"Recognized extension {extension} only; moderate heuristic confidence.")
    else:
        confidence = 0.0
        codes.append("unknown")
        reasons.append("No recognized extension or header; review required.")
    if evidence["size"] == 0:
        codes.append("empty_file")
        reasons.append("File is empty; no header evidence is available.")
    review = mismatch or not (known or signature)
    label = _SIMPLE.get(category, "Other") if preset == "simple" else category.value
    for rule in rules or []:
        if _matches(rule, path, extension, signature):
            label = rule["category"]
            evidence["rule"] = {key: rule.get(key) for key in ("id", "name", "kind", "pattern")}
            codes.insert(0, "rule_match")
            reasons.insert(0, f"Matched rule {rule.get('name') or rule.get('id') or '(unnamed)'} ({rule['kind']}: {rule['pattern']}).")
            confidence = 0.35 if mismatch else 0.90
            review = mismatch
            # A rule supplies classification evidence even for an unknown suffix.
            if "unknown" in codes:
                codes.remove("unknown")
                reasons.remove("No recognized extension or header; review required.")
            break
    result.update(category=label, confidence=confidence, reason=" ".join(reasons),
                  reason_codes=codes, review_required=bool(review))
    return result

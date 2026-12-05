"""Contract, evidence, rules, and no-follow tests for local classification."""

import os
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src import classification
from src.classification import CATEGORIES, HEADER_LIMIT, SIGNATURES, classify_file
from src.file_detector import FileCategory


PNG = b"\x89PNG\r\n\x1a\n"
ZIP = b"PK\x03\x04"
PDF = b"%PDF-1.7\n"
GZIP = b"\x1f\x8b\x08\x00" + bytes(6)
ELF = b"\x7fELF\x02\x01\x01" + bytes(9)
PE = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\x00\x00"
MP4 = (24).to_bytes(4, "big") + b"ftypmp42" + bytes(4) + b"isommp42"
MP3 = b"ID3\x04\x00\x00" + bytes(4)


class TestClassification(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # macOS temporary directories can have symlinked system ancestors.
        self.root = Path(self.temp.name).resolve()

    def file(self, name, content=b"plain text"):
        path = self.root / name
        path.write_bytes(content)
        return path

    def rule(self, kind, pattern, category, **kwargs):
        return {"id": "test-rule", "name": "Test rule", "enabled": True,
                "kind": kind, "pattern": pattern, "category": category, **kwargs}

    def test_contract_metadata_and_determinism(self):
        path = self.file("IMAGE.PNG", PNG)
        os.utime(path, (1700000000, 1700000000))
        result = classify_file(path)
        self.assertEqual(set(result), {"category", "confidence", "reason", "reason_codes",
                                       "evidence", "review_required"})
        self.assertEqual(result, classify_file(path))
        self.assertEqual(result["category"], "Images")
        self.assertIsInstance(result["confidence"], float)
        self.assertIsInstance(result["review_required"], bool)
        self.assertFalse(result["review_required"])
        self.assertIn("signature_agreement", result["reason_codes"])
        self.assertEqual(result["evidence"], {"extension": ".png", "signature": "PNG",
                                             "size": len(PNG), "modified": 1700000000.0,
                                             "mismatch": False,
                                             "header_sha256": hashlib.sha256(PNG).hexdigest()})

    def test_all_signatures(self):
        cases = [
            ("PNG", PNG, "Images"), ("JPEG", b"\xff\xd8\xff\xe0", "Images"),
            ("GIF", b"GIF89a", "Images"), ("PDF", PDF, "Documents"),
            ("ZIP", ZIP, "Archives"), ("GZIP", GZIP, "Archives"),
            ("7ZIP", b"7z\xbc\xaf\x27\x1c", "Archives"),
            ("RAR", b"Rar!\x1a\x07\x00", "Archives"),
            ("FLAC", b"fLaC", "Audio"), ("WAV", b"RIFF" + bytes(4) + b"WAVE", "Audio"),
            ("MP3", MP3, "Audio"), ("MP4", MP4, "Videos"),
            ("SQLite", b"SQLite format 3\x00", "Data"),
            ("ELF", ELF, "System"), ("PE", PE, "System"),
        ]
        self.assertEqual(set(SIGNATURES), {label for label, _, _ in cases})
        for label, header, category in cases:
            with self.subTest(signature=label):
                result = classify_file(self.file("no-extension", header), "detailed")
                self.assertEqual(result["evidence"]["signature"], label)
                self.assertEqual(result["category"], category)
                self.assertFalse(result["review_required"])
                self.assertIn("signature_detected", result["reason_codes"])

    def test_signature_variants(self):
        frame = b"\xff\xfb\x90\x00" + bytes(413)
        for header, label in ((b"GIF87a", "GIF"), (b"PK\x05\x06" + bytes(18), "ZIP"),
                              (b"Rar!\x1a\x07\x01\x00", "RAR"),
                              (frame + frame, "MP3")):
            with self.subTest(label=label):
                self.assertEqual(classify_file(self.file("unknown", header))["evidence"]["signature"], label)

    def test_conservative_signature_detection(self):
        cases = [b"PNG", b"GIF", b"%PDF-", b"%PDF-xx", b"MZ" + bytes(100),
                 b"RIFF" + bytes(4) + b"AVI ", b"ID3", b"ID3\xff" + bytes(6),
                 b"ID3\x04\x00\x00\xff" + bytes(3), b"\x1f\x8b\x08", b"\xff\xfb\x90\x00",
                 b"\x7fELF" + bytes(12), (24).to_bytes(4, "big") + b"ftypavif" + bytes(12)]
        for header in cases:
            with self.subTest(header=header):
                result = classify_file(self.file("unrecognized", header))
                self.assertIsNone(result["evidence"]["signature"])
                self.assertTrue(result["review_required"])

    def test_mismatch_and_same_category_misnaming(self):
        for name, header in (("photo.png", PDF), ("photo.jpg", PNG),
                             ("manual.pdf", ZIP), ("sheet.xlsx", PNG),
                             ("not-an-archive.tar.gz", ZIP)):
            with self.subTest(name=name):
                result = classify_file(self.file(name, header))
                self.assertTrue(result["review_required"])
                self.assertTrue(result["evidence"]["mismatch"])
                self.assertIn("signature_mismatch", result["reason_codes"])
                self.assertIn("conflicts", result["reason"])
                self.assertIn("extension_category", result["evidence"])
                self.assertIn("signature_category", result["evidence"])

    def test_container_compatibility_does_not_claim_subtype_validation(self):
        for ext, category in (("DOCX", "Documents"), ("xlsx", "Documents"),
                              ("pptx", "Documents"), ("epub", "Ebooks"),
                              ("apk", "Mobile"), ("odt", "Documents"), ("ipa", "Mobile")):
            with self.subTest(ext=ext):
                result = classify_file(self.file("container." + ext, ZIP), "detailed")
                self.assertEqual(result["category"], category)
                self.assertEqual(result["evidence"]["signature"], "ZIP")
                self.assertFalse(result["evidence"]["mismatch"])
                self.assertFalse(result["review_required"])
                self.assertIn("container_compatible", result["reason_codes"])
                self.assertIn("not inspected", result["reason"])

    def test_compound_extensions_and_extension_only_confidence(self):
        for suffix in ("TAR.GZ", "TAR.BZ2", "TAR.XZ"):
            result = classify_file(self.file("backup." + suffix))
            self.assertEqual(result["evidence"]["extension"], "." + suffix.lower())
            self.assertEqual(result["category"], "Archives")
            self.assertIn("extension_only", result["reason_codes"])
            self.assertFalse(result["review_required"])
            self.assertIn("moderate", result["reason"])
        agreement = classify_file(self.file("backup.TAR.GZ", GZIP))
        self.assertGreater(agreement["confidence"], result["confidence"])

    def test_empty_files_and_unknown(self):
        for name in ("empty.txt", "empty.weird"):
            result = classify_file(self.file(name, b""))
            self.assertEqual(result["evidence"]["size"], 0)
            self.assertIsNone(result["evidence"]["signature"])
            self.assertIn("empty_file", result["reason_codes"])
            self.assertEqual(result["review_required"], name.endswith("weird"))
        result = classify_file(self.file("file.unknown"))
        self.assertEqual(result["category"], "Other")
        self.assertTrue(result["review_required"])
        self.assertEqual(result["confidence"], 0.0)
        self.assertIn("unknown", result["reason_codes"])

    def test_presets_and_categories(self):
        self.assertEqual(CATEGORIES, [category.value for category in FileCategory])
        for suffix, detailed, simple in (("epub", "Ebooks", "Documents"),
                                          ("css", "Web", "Code"), ("json", "Data", "Code"),
                                          ("exe", "System", "Other"), ("apk", "Mobile", "Other"),
                                          ("ttf", "Fonts", "Other"), ("obj", "3D Models", "Other"),
                                          ("zzz", "Miscellaneous", "Other")):
            path = self.file("file." + suffix)
            self.assertEqual(classify_file(path, "detailed")["category"], detailed)
            self.assertEqual(classify_file(path)["category"], simple)
        with self.assertRaises(ValueError):
            classify_file(self.root / "missing", "invalid")

    def test_rule_priority_disabled_and_explanation(self):
        rules = [self.rule("extension", ".png", "Disabled", enabled=False),
                 self.rule("filename", "photo*", "My Pictures", id="winner", name="Photo rule"),
                 self.rule("signature", "PNG", "Later")]
        result = classify_file(self.file("PHOTO.PNG", PNG), rules=rules)
        self.assertEqual(result["category"], "My Pictures")
        self.assertIn("rule_match", result["reason_codes"])
        self.assertIn("Photo rule", result["reason"])
        self.assertEqual(result["evidence"]["rule"]["id"], "winner")
        self.assertFalse(result["review_required"])

    def test_rule_patterns(self):
        cases = [("extension", "TXT", "notes.TXT", b"text"),
                 ("extension", "*.tar.gz", "archive.TAR.GZ", GZIP),
                 ("extension", ".p?g", "image.png", PNG),
                 ("filename", "invoice-[0-9]*.txt", "INVOICE-123.TXT", b"text"),
                 ("signature", "pNg", "unknown", PNG),
                 ("signature", "SQ*", "database", b"SQLite format 3\x00")]
        for kind, pattern, name, content in cases:
            with self.subTest(kind=kind, pattern=pattern):
                result = classify_file(self.file(name, content), rules=[self.rule(kind, pattern, "Custom")])
                self.assertEqual(result["category"], "Custom")
                self.assertFalse(result["review_required"])
        path = self.file("photo.png", PNG)
        for kind, pattern in (("filename", "*/photo.png"), ("extension", ".jpg"),
                              ("signature", "PDF"), ("signature", ""), ("invalid", "*")):
            result = classify_file(path, rules=[self.rule(kind, pattern, "No match")])
            self.assertEqual(result["category"], "Images")

    def test_rule_cannot_clear_mismatch(self):
        result = classify_file(self.file("wrong.txt", PNG), rules=[self.rule("signature", "PNG", "Images")])
        self.assertEqual(result["category"], "Images")
        self.assertTrue(result["review_required"])
        self.assertTrue(result["evidence"]["mismatch"])
        self.assertIn("signature_mismatch", result["reason_codes"])
        self.assertIn("conflicts", result["reason"])

    def test_rule_is_evidence_for_otherwise_unknown(self):
        result = classify_file(self.file("invoice.custom"), rules=[self.rule("filename", "invoice.*", "Invoices")])
        self.assertEqual(result["category"], "Invoices")
        self.assertFalse(result["review_required"])
        self.assertNotIn("unknown", result["reason_codes"])
        self.assertNotIn("review required", result["reason"])

    def test_header_read_is_bounded(self):
        path = self.file("large.png", PNG + bytes(10000))
        with patch("src.classification.os.read", wraps=os.read) as read:
            result = classify_file(path)
        self.assertEqual(result["evidence"]["size"], 10008)
        read.assert_called_once()
        self.assertEqual(read.call_args.args[1], HEADER_LIMIT)
        late_pe = b"MZ" + bytes(58) + (5000).to_bytes(4, "little") + bytes(4936) + b"PE\x00\x00"
        self.assertIsNone(classify_file(self.file("late-pe", late_pe))["evidence"]["signature"])

    def test_missing_and_unreadable(self):
        result = classify_file(self.root / "missing.txt")
        self.assertTrue(result["review_required"])
        self.assertEqual(result["reason_codes"], ["unreadable"])
        self.assertIsNone(result["evidence"]["size"])
        path = self.file("private.txt")
        with patch("src.classification.os.read", side_effect=PermissionError):
            result = classify_file(path)
        self.assertTrue(result["review_required"])
        self.assertEqual(result["evidence"]["size"], 10)
        self.assertIsNone(result["evidence"]["signature"])

    def test_symlinks_including_parent_and_dangling(self):
        target = self.file("target.png", PNG)
        link = self.root / "link.png"
        try:
            link.symlink_to(target)
        except OSError as exc:
            if os.name == "nt" and exc.winerror == 1314:
                self.skipTest("Windows symlink privilege is unavailable")
            raise
        dangling = self.root / "dangling.png"
        dangling.symlink_to(self.root / "missing")
        directory_link = self.root / "linked-directory"
        directory_link.symlink_to(self.root, target_is_directory=True)
        with patch("src.classification.os.read", side_effect=AssertionError("must not read links")):
            for path in (link, dangling, directory_link / "target.png"):
                with self.subTest(path=path):
                    result = classify_file(path, rules=[self.rule("extension", ".png", "Override")])
                    self.assertTrue(result["review_required"])
                    self.assertEqual(result["reason_codes"], ["symlink"])
                    self.assertIsNone(result["evidence"]["signature"])
                    self.assertNotEqual(result["category"], "Override")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "Requires POSIX FIFOs")
    def test_nonregular_files_are_not_opened(self):
        fifo = self.root / "pipe.png"
        os.mkfifo(fifo)
        original_open = os.open
        opened_names = []

        def tracked_open(name, *args, **kwargs):
            opened_names.append(name)
            return original_open(name, *args, **kwargs)

        # Keep capability detection working while replacing os.open.
        with patch("src.classification.os.open", side_effect=tracked_open) as mocked_open:
            with patch("src.classification.os.supports_dir_fd", os.supports_dir_fd | {mocked_open}):
                for path in (fifo, self.root):
                    result = classify_file(path)
                    self.assertEqual(result["reason_codes"], ["nonregular"])
                    self.assertTrue(result["review_required"])
        self.assertNotIn("pipe.png", opened_names)
        self.assertNotIn(self.root.name, opened_names[-len(self.root.parts) + 1:])

    def test_directory_is_never_read(self):
        with patch("src.classification.os.read", side_effect=AssertionError("must not read")):
            result = classify_file(self.root, rules=[self.rule("filename", "*", "Override")])
        self.assertEqual(result["reason_codes"], ["nonregular"])
        self.assertTrue(result["review_required"])
        self.assertNotEqual(result["category"], "Override")

    @unittest.skipIf(os.name == "nt", "Windows uses native no-follow handles")
    def test_missing_posix_capabilities_fail_closed(self):
        path = self.file("image.png", PNG)
        with patch("src.classification.os.supports_dir_fd", set()):
            result = classify_file(path)
        self.assertEqual(result["reason_codes"], ["unsafe_path"])
        self.assertTrue(result["review_required"])

    @unittest.skipUnless(os.name == "nt", "Requires Windows handles")
    def test_windows_nested_unicode_and_long_paths(self):
        import shutil

        directory = self.root / "nested space-é"
        directory.mkdir()
        self.addCleanup(shutil.rmtree, "\\\\?\\" + str(directory))
        path = directory / "image.png"
        path.write_bytes(PNG + bytes(10000))
        result = classify_file(path, rules=[self.rule("signature", "PNG", "Pictures")])
        self.assertEqual(result["category"], "Pictures")
        self.assertFalse(result["review_required"])
        self.assertEqual(result["evidence"]["size"], 10008)
        while len(str(directory)) < 280:
            directory = directory / ("long-directory-" + "a" * 30)
            os.mkdir("\\\\?\\" + str(directory))
        path = directory / "long.png"
        with open("\\\\?\\" + str(path), "wb") as stream:
            stream.write(PNG)
        result = classify_file(path)
        self.assertEqual(result["evidence"]["signature"], "PNG")
        self.assertFalse(result["review_required"])

    @unittest.skipUnless(os.name == "nt", "Requires Windows paths")
    def test_windows_ambiguous_and_remote_paths_rejected_before_open(self):
        paths = [self.root / "NUL.txt", self.root / "COM¹.png", self.root / "photo.png:stream",
                 self.root / "trailing.", self.root / "trailing ", self.root / ".." / "photo.png",
                 Path(r"\\.\NUL"), Path(r"\\server\share\photo.png"),
                 Path("\\\\?\\" + str(self.root / "photo.png"))]
        with patch.object(classification._WindowsFiles, "open", side_effect=AssertionError("must not open")):
            for path in paths:
                with self.subTest(path=path):
                    result = classify_file(path)
                    self.assertEqual(result["reason_codes"], ["unsafe_path"])
                    self.assertTrue(result["review_required"])

    @unittest.skipUnless(os.name == "nt", "Requires Windows junctions")
    def test_windows_junction_parent_and_leaf_not_followed(self):
        import subprocess

        target = self.root / "target"
        target.mkdir()
        (target / "photo.png").write_bytes(PNG)
        junction = self.root / "junction"
        command = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(junction), str(target)],
                                 capture_output=True)
        self.assertEqual(command.returncode, 0, command.stdout + command.stderr)
        self.addCleanup(os.rmdir, junction)
        with patch("src.classification.os.read", side_effect=AssertionError("must not read")):
            for path in (junction, junction / "photo.png"):
                result = classify_file(path, rules=[self.rule("filename", "*", "Override")])
                self.assertEqual(result["reason_codes"], ["symlink"])
                self.assertTrue(result["review_required"])
                self.assertNotEqual(result["category"], "Override")

    @unittest.skipUnless(os.name == "nt", "Requires Windows sharing semantics")
    def test_windows_parents_and_leaf_pinned_until_read_finishes(self):
        directory = self.root / "parent"
        directory.mkdir()
        path = directory / "photo.png"
        path.write_bytes(PNG)
        original_read = os.read
        files = classification._WindowsFiles()
        checked = []

        def read(fd, limit):
            for target in (directory, path):
                with self.assertRaises(PermissionError) as rename_error:
                    os.rename(target, target.with_name(target.name + "-moved"))
                self.assertEqual(rename_error.exception.winerror, 32)
                # Reparse changes require write access, which must also be denied.
                with self.assertRaises(PermissionError) as write_error:
                    handle = files.open(target, 0x40000000)
                    files.close(handle)
                self.assertEqual(write_error.exception.winerror, 32)
                checked.append(target)
            return original_read(fd, limit)

        with patch("src.classification.os.read", side_effect=read):
            result = classify_file(path)
        self.assertFalse(result["review_required"])
        self.assertEqual(checked, [directory, path])
        for target in (directory, path):
            files.close(files.open(target, 0x40000000))
        path.rename(directory / "renamed.png")
        directory.rename(self.root / "renamed-parent")

    @unittest.skipUnless(os.name == "nt", "Requires Windows sharing semantics")
    def test_windows_active_writer_fails_closed(self):
        path = self.file("photo.png", PNG)
        files = classification._WindowsFiles()
        writer = files.open(path, 0x40000000)
        try:
            with patch("src.classification.os.read", side_effect=AssertionError("must not read")):
                result = classify_file(path, rules=[self.rule("filename", "*", "Override")])
            self.assertEqual(result["reason_codes"], ["unreadable"])
            self.assertTrue(result["review_required"])
            self.assertNotEqual(result["category"], "Override")
        finally:
            files.close(writer)
        self.assertFalse(classify_file(path)["review_required"])

    @unittest.skipUnless(os.name == "nt", "Requires Windows handles")
    def test_windows_identity_change_rejected_without_reading(self):
        path = self.file("photo.png", PNG)
        original_info = classification._WindowsFiles.info
        leaf_checks = []

        def info(files, handle, directory):
            result = original_info(files, handle, directory)
            if not directory:
                leaf_checks.append(handle)
                if len(leaf_checks) == 2:
                    result.index_low ^= 1
            return result

        with patch.object(classification._WindowsFiles, "info", info):
            with patch("src.classification.os.read", side_effect=AssertionError("must not read")):
                result = classify_file(path, rules=[self.rule("filename", "*", "Override")])
        self.assertEqual(result["reason_codes"], ["file_changed"])
        self.assertTrue(result["review_required"])
        self.assertNotEqual(result["category"], "Override")
        path.rename(self.root / "renamed.png")

    @unittest.skipUnless(os.name == "nt", "Requires Windows handles")
    def test_windows_failure_paths_release_handles(self):
        import msvcrt

        directory = self.root / "parent"
        directory.mkdir()
        path = directory / "photo.png"
        path.write_bytes(PNG)
        for target, name in ((classification._WindowsFiles, "info"),
                             (msvcrt, "open_osfhandle"), (os, "fstat"), (os, "read")):
            with self.subTest(failure=name):
                with patch.object(target, name, side_effect=OSError("injected failure")):
                    result = classify_file(path)
                self.assertEqual(result["reason_codes"], ["unreadable"])
                self.assertTrue(result["review_required"])
                renamed = path.rename(directory / "renamed.png")
                renamed.rename(path)
                moved = directory.rename(self.root / "moved")
                moved.rename(directory)
        self.assertFalse(classify_file(path)["review_required"])


if __name__ == "__main__":
    unittest.main()

"""Tests for archive extraction."""

import io
import os
import stat
import tarfile
import zipfile
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from lutris.util.extract import TARFILE_HAS_FILTERS, ExtractError, _only_skipped_symlinks, extract_archive


def make_zip(path, files):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)


def make_tgz(path, name, data):
    with tarfile.open(path, "w:gz") as archive:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))


def zip_bytes(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class TestNestedArchives(TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.tmp = self._tmp.name
        self.dest = os.path.join(self.tmp, "dest")
        os.mkdir(self.dest)

    def tearDown(self):
        self._tmp.cleanup()

    def test_inner_archive_is_kept_by_default(self):
        """A Humble zip holding a MojoSetup installer must leave the installer for a later step."""
        # MojoSetup installers are a shell script with a zip appended; zipfile still detects them
        installer = b"#!/bin/sh\nexit 0\n" + zip_bytes({"data/game.bin": b"game"})
        outer = os.path.join(self.tmp, "Game-Installer_Humble_Linux.zip")
        make_zip(outer, {"Game-Installer": installer})

        extract_archive(outer, self.dest)

        self.assertEqual(os.listdir(self.dest), ["Game-Installer"])
        with open(os.path.join(self.dest, "Game-Installer"), "rb") as inner:
            self.assertEqual(inner.read(), installer)

    def test_inner_archive_is_extracted_when_nested(self):
        """GameJolt wraps its builds in a tar.gz around the real archive."""
        outer = os.path.join(self.tmp, "gamejoltbuild.tar.gz")
        make_tgz(outer, "build.zip", zip_bytes({"game/run.sh": b"#!/bin/sh\n"}))

        extract_archive(outer, self.dest, extract_nested=True)

        self.assertEqual(os.listdir(self.dest), ["run.sh"])


class TestUnsafeTarMembers(TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.tmp = self._tmp.name
        self.dest = os.path.join(self.tmp, "dest")
        os.mkdir(self.dest)

    def tearDown(self):
        self._tmp.cleanup()

    def make_tar(self, members):
        path = os.path.join(self.tmp, "archive.tar.gz")
        with tarfile.open(path, "w:gz") as archive:
            for info, data in members:
                archive.addfile(info, io.BytesIO(data) if data is not None else None)
        return path

    def file_member(self, name, data=b"data"):
        info = tarfile.TarInfo(name)
        info.size = len(data)
        return info, data

    def symlink_member(self, name, target):
        info = tarfile.TarInfo(name)
        info.type = tarfile.SYMTYPE
        info.linkname = target
        return info, None

    def test_member_with_an_absolute_path_stays_in_the_destination(self):
        escaped = os.path.join(self.tmp, "escaped.txt")
        archive = self.make_tar([self.file_member(escaped)])
        extract_archive(archive, self.dest)
        self.assertFalse(os.path.exists(escaped))

    def test_symlink_pointing_outside_the_destination_is_refused(self):
        archive = self.make_tar([self.symlink_member("game/link", "/etc")])
        with self.assertRaises(ExtractError):
            extract_archive(archive, self.dest)

    def test_relative_symlink_inside_the_archive_is_kept(self):
        archive = self.make_tar(
            [
                self.file_member("game/lib/libfoo.so.1"),
                self.symlink_member("game/lib/libfoo.so", "libfoo.so.1"),
            ]
        )
        extract_archive(archive, self.dest)
        link = os.path.join(self.dest, "lib", "libfoo.so")
        self.assertTrue(os.path.islink(link))
        self.assertEqual(os.readlink(link), "libfoo.so.1")


class TestFailedExtraction(TestCase):
    """7-Zip's exit status must be checked, or a damaged archive installs only partly."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dest = os.path.join(self._tmp.name, "dest")
        os.mkdir(self.dest)
        # Random data doesn't compress, so cutting the archive short cuts off whole files
        self.files = {"first.bin": os.urandom(100_000), "second.bin": os.urandom(100_000)}
        self.archive = os.path.join(self._tmp.name, "game.zip")
        make_zip(self.archive, self.files)

    def test_truncated_archive_is_an_error(self):
        with open(self.archive, "rb") as archive_file:
            data = archive_file.read()
        with open(self.archive, "wb") as archive_file:
            archive_file.write(data[: len(data) * 3 // 4])
        with self.assertRaises(ExtractError):
            extract_archive(self.archive, self.dest)
        self.assertEqual(os.listdir(self.dest), [])

    def test_file_that_is_not_an_archive_is_an_error(self):
        with open(self.archive, "wb") as archive_file:
            archive_file.write(os.urandom(10_000))
        with self.assertRaises(ExtractError):
            extract_archive(self.archive, self.dest)
        self.assertEqual(os.listdir(self.dest), [])

    def test_exe_that_is_not_an_archive_is_an_error(self):
        setup_path = os.path.join(self._tmp.name, "setup.exe")
        with open(setup_path, "wb") as setup_file:
            setup_file.write(os.urandom(10_000))
        with self.assertRaises(ExtractError):
            extract_archive(setup_path, self.dest)
        self.assertEqual(os.listdir(self.dest), [])

    def test_data_after_the_archive_is_tolerated(self):
        with open(self.archive, "ab") as archive_file:
            archive_file.write(os.urandom(5_000))
        extract_archive(self.archive, self.dest, merge_single=False)
        self.assertEqual(sorted(os.listdir(self.dest)), sorted(self.files))

    def test_symlink_7zip_skips_is_only_a_warning(self):
        # 7-Zip 22+ refuses this link even though it points inside the archive
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("game/sub/a", b"data")
            link = zipfile.ZipInfo("game/sub/deep/l")
            link.create_system = 3
            link.external_attr = 0o120777 << 16
            archive.writestr(link, "../a")
        extract_archive(self.archive, self.dest)
        self.assertTrue(os.path.isfile(os.path.join(self.dest, "sub", "a")))


class TestOnlySkippedSymlinks(TestCase):
    SKIPPED = "ERROR: Dangerous symbolic link path was ignored : game/l : ../a"

    def test_skipped_symlinks_alone_are_a_warning(self):
        self.assertTrue(_only_skipped_symlinks(self.SKIPPED + "\n" + self.SKIPPED))

    def test_any_other_error_is_still_an_error(self):
        self.assertFalse(_only_skipped_symlinks(self.SKIPPED + "\nERROR: CRC Failed : second.bin"))

    def test_no_errors_reported_is_not_a_pass(self):
        self.assertFalse(_only_skipped_symlinks(""))


def make_tar(path, members):
    """Write a tar holding (TarInfo, data) pairs; data is None for links and directories."""
    with tarfile.open(path, "w") as archive:
        for info, data in members:
            if data is not None:
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            else:
                archive.addfile(info)


def tar_file(name, mode):
    info = tarfile.TarInfo(name)
    info.mode = mode
    return info, b"#!/bin/sh\n"


def tar_symlink(name, target):
    info = tarfile.TarInfo(name)
    info.type = tarfile.SYMTYPE
    info.linkname = target
    return info, None


def file_mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


def trust_tar_contents_by_default(test_case):
    """Make tarfile extract without a filter unless asked for one, as before Python 3.14.
    Otherwise Python 3.14's default would hide whether Lutris asks for the data filter."""
    if TARFILE_HAS_FILTERS:
        trusting = patch.object(tarfile.TarFile, "extraction_filter", staticmethod(tarfile.fully_trusted_filter))
        trusting.start()
        test_case.addCleanup(trusting.stop)


class TestTarPermissions(TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dest = os.path.join(self._tmp.name, "dest")
        os.mkdir(self.dest)
        self.archive = os.path.join(self._tmp.name, "game.tar")
        trust_tar_contents_by_default(self)

    def test_executable_bits_are_kept(self):
        make_tar(self.archive, [tar_file("run.sh", 0o755), tar_file("private.sh", 0o700), tar_file("data.bin", 0o644)])
        extract_archive(self.archive, self.dest)
        self.assertEqual(file_mode(os.path.join(self.dest, "run.sh")), 0o755)
        self.assertEqual(file_mode(os.path.join(self.dest, "private.sh")), 0o700)
        self.assertEqual(file_mode(os.path.join(self.dest, "data.bin")), 0o644)

    def test_executable_bits_are_kept_without_extraction_filters(self):
        make_tar(self.archive, [tar_file("run.sh", 0o755), tar_file("data.bin", 0o644)])
        # As on Python 3.10.0, which predates extraction filters
        with patch("lutris.util.extract.TARFILE_HAS_FILTERS", False):
            extract_archive(self.archive, self.dest)
        self.assertEqual(file_mode(os.path.join(self.dest, "run.sh")), 0o755)
        self.assertEqual(file_mode(os.path.join(self.dest, "data.bin")), 0o644)

    @skipUnless(TARFILE_HAS_FILTERS, "needs tarfile extraction filters")
    def test_dangerous_mode_bits_are_removed(self):
        make_tar(
            self.archive, [tar_file("setuid.sh", 0o4755), tar_file("setgid.sh", 0o2755), tar_file("shared.sh", 0o777)]
        )
        extract_archive(self.archive, self.dest)
        for name in ("setuid.sh", "setgid.sh", "shared.sh"):
            with self.subTest(name=name):
                self.assertEqual(file_mode(os.path.join(self.dest, name)), 0o755)


@skipUnless(TARFILE_HAS_FILTERS, "needs tarfile extraction filters")
class TestTarPathTraversal(TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dest = os.path.join(self._tmp.name, "dest")
        os.mkdir(self.dest)
        self.archive = os.path.join(self._tmp.name, "game.tar")
        trust_tar_contents_by_default(self)

    def assert_rejected(self, members):
        make_tar(self.archive, members)
        with self.assertRaises(ExtractError):
            extract_archive(self.archive, self.dest)
        # Nothing written beside the destination, and no partial extraction left in it
        self.assertEqual(sorted(os.listdir(self._tmp.name)), ["dest", "game.tar"])
        self.assertEqual(os.listdir(self.dest), [])

    def test_parent_directory_member_is_rejected(self):
        self.assert_rejected([tar_file("game/run.sh", 0o755), tar_file("../../escaped.sh", 0o755)])

    def test_absolute_symlink_is_rejected(self):
        self.assert_rejected([tar_file("game/run.sh", 0o755), tar_symlink("game/passwd", "/etc/passwd")])

    def test_symlink_out_of_the_archive_is_rejected(self):
        self.assert_rejected([tar_file("game/run.sh", 0o755), tar_symlink("game/escape", "../../..")])

    def test_relative_symlink_inside_the_archive_is_kept(self):
        make_tar(self.archive, [tar_file("game/run.sh", 0o755), tar_symlink("game/start.sh", "run.sh")])
        extract_archive(self.archive, self.dest)
        self.assertEqual(os.readlink(os.path.join(self.dest, "start.sh")), "run.sh")

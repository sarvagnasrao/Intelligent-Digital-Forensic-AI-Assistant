"""Fixture-driven image-reader and filesystem matrix for P02-03.

Every byte read by these tests comes from a synthetic fixture that is copied
into ``tmp_path`` before use. The committed evidence kit and the demo-case
images are opened read-only and are never modified. Native pytsk3 is used for
every filesystem assertion: no native check is mocked or substituted.

Known limitations are asserted as *error contracts*, not as false green
results:

* There is no real EWF fixture and ``pyewf`` is not installed here, so EWF
  decompression is NOT validated. Segment-set rules and the raw fallback are
  validated, and the absence of native EWF support is made explicit.
* FAT12 (small floppy image) and FAT32 (acquired HDD/mobile-storage images)
  are validated with real pytsk3. MBR and GPT containers are built around the
  FAT12 image and parsed by real pytsk3. FAT16, NTFS, exFAT and ext2/3/4 have
  no synthetic fixture here, so their readers are NOT validated; random/
  encrypted bytes are used to assert the honest "cannot determine filesystem"
  contract.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import struct
import zlib
from pathlib import Path

import pytest

import worker.main as worker

REPO = Path(__file__).resolve().parents[1]
SPLIT_DIR = REPO / "forensic_case_kit" / "evidence" / "DISK-03_SplitRaw"
SMALL_MANIFEST = REPO / "forensic_case_kit" / "split_image_manifest_small.json"
FAT12_SOURCE = REPO / "tests" / "demo_case" / "aurora_expanded" / "aurora_expanded.img"
ACQUIRED_IMAGES = (
    REPO / "tests" / "demo_case" / "aurora_big" / "computer_hdd.img",
    REPO / "tests" / "demo_case" / "aurora_big" / "mobile_storage.img",
)
SPLIT_NAMES = ("AURORA-SPLIT.001", "AURORA-SPLIT.002", "AURORA-SPLIT.003")
LARGE_SPLIT_LAST = SPLIT_DIR / "AURORA-BIG-SPLIT.004"
LARGE_SPLIT_BYTES = 315187200
SEGMENT_SIZE = 524288
FAT12_BYTES = 1474560

# Values confirmed against the installed pytsk3 extension:
# TSK_FS_TYPE_FAT12 == 2, TSK_FS_TYPE_FAT32 == 8.
FAT12_FTYPE = 2
FAT32_FTYPE = 8
KNOWN_FILES = {"BRIEF.TXT", "INTAKE.TXT", "DEVICE.TXT", "CHAT.TXT", "ACCESS.LOG"}
FS_WITHOUT_FIXTURE = ("FAT16", "NTFS", "exFAT", "ext2", "ext3", "ext4")


pytestmark = pytest.mark.skipif(
    not worker.PYTSK3_AVAILABLE, reason="pytsk3 is required for native image reads"
)


@pytest.fixture(autouse=True)
def isolated_worker(monkeypatch):
    """Keep worker globals and authorization config deterministic per test."""
    monkeypatch.setattr(worker, "EVIDENCE_AUTH_ENABLED", False)
    monkeypatch.setattr(worker, "_img_info", None)
    monkeypatch.setattr(worker, "_fs_info", None)
    yield
    monkeypatch.setattr(worker, "_img_info", None)
    monkeypatch.setattr(worker, "_fs_info", None)


@pytest.fixture
def fat12_bytes():
    """Read the synthetic FAT12 source image; never write to it."""
    return FAT12_SOURCE.read_bytes()


@pytest.fixture
def fat12_image(tmp_path, fat12_bytes):
    image = tmp_path / "synthetic.img"
    image.write_bytes(fat12_bytes)
    return image


@pytest.fixture
def split_set(tmp_path):
    """Copy the committed synthetic split set into a throwaway directory."""
    target = tmp_path / "split"
    target.mkdir()
    for name in SPLIT_NAMES:
        shutil.copy2(SPLIT_DIR / name, target / name)
    return target


@pytest.fixture
def manifest():
    return json.loads(SMALL_MANIFEST.read_text(encoding="utf-8"))


def _mbr_image(tmp_path, fat12_bytes, start_lba=4, type_byte=0x01):
    """Wrap the synthetic FAT12 image in a real MBR partition table."""
    mbr = bytearray(start_lba * 512)
    mbr[510:512] = b"\x55\xaa"
    mbr[446 + 4] = type_byte
    struct.pack_into("<I", mbr, 446 + 8, start_lba)
    struct.pack_into("<I", mbr, 446 + 12, len(fat12_bytes) // 512)
    path = tmp_path / "synthetic_mbr.img"
    path.write_bytes(bytes(mbr) + fat12_bytes)
    return path, start_lba * 512


def _gpt_image(tmp_path, fat12_bytes, start_lba=34):
    """Wrap the synthetic FAT12 image in a valid GPT (with CRCs and backup)."""
    part_sectors = len(fat12_bytes) // 512
    last = start_lba + part_sectors + 33
    disk = bytearray((last + 1) * 512)

    disk[510:512] = b"\x55\xaa"  # protective MBR
    disk[446 + 4] = 0xEE
    struct.pack_into("<I", disk, 446 + 8, 1)
    struct.pack_into("<I", disk, 446 + 12, last)

    entries = bytearray(128 * 128)
    entry = bytearray(128)
    entry[0:16] = bytes.fromhex("A2A0D0EBE5B9334487C068B6B72699C7")  # MS basic data
    entry[16:32] = bytes.fromhex("112233445566778899AABBCCDDEEFF")
    struct.pack_into("<Q", entry, 32, start_lba)
    struct.pack_into("<Q", entry, 40, start_lba + part_sectors - 1)
    label = "IDFA FAT12".encode("utf-16-le")
    entry[56:56 + len(label)] = label
    entries[0:128] = entry
    disk[2 * 512:2 * 512 + len(entries)] = entries

    def header(current, backup, entries_lba):
        hdr = bytearray(92)
        hdr[0:8] = b"EFI PART"
        struct.pack_into("<I", hdr, 8, 0x00010000)
        struct.pack_into("<I", hdr, 12, 92)
        struct.pack_into("<Q", hdr, 24, current)
        struct.pack_into("<Q", hdr, 32, backup)
        struct.pack_into("<Q", hdr, 40, 2)
        struct.pack_into("<Q", hdr, 48, last - 33)
        struct.pack_into("<I", hdr, 80, 128)
        struct.pack_into("<I", hdr, 84, 128)
        struct.pack_into("<Q", hdr, 72, entries_lba)
        struct.pack_into("<I", hdr, 88, zlib.crc32(bytes(entries)) & 0xFFFFFFFF)
        struct.pack_into("<I", hdr, 16, zlib.crc32(bytes(hdr)) & 0xFFFFFFFF)
        return hdr

    disk[512:512 + 92] = header(1, last, 2)
    disk[last * 512:last * 512 + 92] = header(last, 1, last - 32)
    disk[(last - 32) * 512:(last - 32) * 512 + len(entries)] = entries
    disk[start_lba * 512:start_lba * 512 + len(fat12_bytes)] = fat12_bytes

    path = tmp_path / "synthetic_gpt.img"
    path.write_bytes(disk)
    return path, start_lba * 512


def _examine(image, operation, params=None):
    return worker._examine_sync(worker.ExamineRequest(
        case_id=1, evidence_id=1, image_path=str(image),
        operation=operation, parameters=params or {},
    ))


# ---------------------------------------------------------------------------
# RAW / DD single images (native FAT12 fixture)
# ---------------------------------------------------------------------------

def test_single_raw_image_segment_set_and_handle(fat12_image):
    assert worker._image_segment_set(fat12_image) == [fat12_image]
    assert worker._raw_image_parts(fat12_image) == [fat12_image]
    handle = worker._create_img_info(str(fat12_image))
    assert type(handle) is worker.pytsk3.Img_Info
    assert handle.get_size() == FAT12_BYTES
    assert worker._is_disk_image(str(fat12_image))


def test_single_raw_image_native_partition_and_filesystem(fat12_image):
    partitions = worker.get_partitions(str(fat12_image))
    assert partitions == [{
        "index": 0, "offset": 0, "size": FAT12_BYTES,
        "type": "No partition table", "flags": 0, "block_size": 512,
    }]
    fs = worker.get_filesystem_info(str(fat12_image), 0)
    assert fs["fs_type"] == FAT12_FTYPE
    assert fs["block_size"] == 512
    assert fs["block_count"] == 2880
    assert fs["root_inum"] == 2


def test_raw_dd_and_raw_suffixes_are_read_by_native_reader(tmp_path, fat12_bytes):
    for suffix in (".dd", ".raw", ".img"):
        image = tmp_path / f"synthetic{suffix}"
        image.write_bytes(fat12_bytes)
        assert worker._is_disk_image(str(image))
        fs = worker.get_filesystem_info(str(image), 0)
        assert fs["fs_type"] == FAT12_FTYPE, suffix
        names = {a["name"] for a in worker.walk_and_extract_artifacts(str(image), 0)}
        assert names >= KNOWN_FILES, suffix


@pytest.mark.parametrize("image", ACQUIRED_IMAGES, ids=["computer_hdd", "mobile_storage"])
def test_acquired_hdd_and_mobile_images_mount_fat32(image):
    """Read-only native validation of the tracked acquired-storage fixtures."""
    assert worker._is_disk_image(str(image))
    assert worker._image_segment_set(image) == [image]
    partitions = worker.get_partitions(str(image))
    assert len(partitions) == 1
    assert partitions[0]["offset"] == 0
    assert partitions[0]["size"] == image.stat().st_size
    fs = worker.get_filesystem_info(str(image), 0)
    assert fs["fs_type"] == FAT32_FTYPE
    assert fs["block_size"] == 512
    names = {a["name"] for a in worker.walk_and_extract_artifacts(str(image), 0)}
    assert {"$MBR", "$FAT1", "$FAT2"} <= names


def test_single_raw_examination_pipeline(fat12_image):
    detected = _examine(fat12_image, "filesystem_detection")
    assert detected.success, detected.error
    filesystems = [r for r in detected.results if r["type"] == "filesystem"]
    assert len(filesystems) == 1
    assert filesystems[0]["data"]["partition_offset"] == 0
    assert filesystems[0]["data"]["fs_type"] == FAT12_FTYPE

    walked = _examine(fat12_image, "file_traversal")
    assert walked.success, walked.error
    listing = [r for r in walked.results if r["type"] == "file_list"]
    assert len(listing) == 1
    assert {a["name"] for a in listing[0]["data"]["files"]} >= KNOWN_FILES


# ---------------------------------------------------------------------------
# Segmented RAW: committed synthetic fixture, including later segments
# ---------------------------------------------------------------------------

def test_committed_split_fixture_hash_matches_manifest(split_set, manifest):
    """The fixture is intact; tests only ever touch copies in tmp_path."""
    assert manifest["source_bytes"] == FAT12_BYTES
    assert manifest["segment_count"] == len(SPLIT_NAMES)
    joined = bytearray()
    for expected in manifest["segments"]:
        data = (split_set / expected["name"]).read_bytes()
        assert len(data) == expected["bytes"]
        assert hashlib.sha256(data).hexdigest() == expected["sha256"]
        joined.extend(data)
    assert len(joined) == manifest["source_bytes"]
    assert hashlib.sha256(bytes(joined)).hexdigest() == manifest["source_sha256"]


def test_original_split_fixture_is_not_modified(manifest):
    """Corruption/truncation tests run on copies; the kit stays byte-identical."""
    for expected in manifest["segments"]:
        data = (SPLIT_DIR / expected["name"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == expected["sha256"]


@pytest.mark.parametrize("selected", SPLIT_NAMES)
def test_segment_set_is_ordered_the_same_from_any_selected_part(split_set, selected):
    expected = [split_set / name for name in SPLIT_NAMES]
    assert worker._raw_image_parts(split_set / selected) == expected
    assert worker._image_segment_set(split_set / selected) == expected


@pytest.mark.parametrize("selected", SPLIT_NAMES)
def test_segmented_reader_total_size_from_later_segment(split_set, selected):
    handle = worker._create_img_info(str(split_set / selected))
    assert isinstance(handle, worker.SegmentedRawImgInfo)
    assert handle.get_size() == FAT12_BYTES


@pytest.mark.parametrize(("offset", "length"), [
    (0, 16),
    (SEGMENT_SIZE - 8, 16),       # straddles .001/.002
    (SEGMENT_SIZE, 16),           # starts .002
    (2 * SEGMENT_SIZE - 8, 16),   # straddles .002/.003
    (FAT12_BYTES - 16, 64),       # tail, clamped to remaining bytes
])
def test_segmented_reader_byte_order_and_offsets(split_set, offset, length):
    handle = worker._create_img_info(str(split_set / SPLIT_NAMES[2]))
    expected = b"".join((split_set / n).read_bytes() for n in SPLIT_NAMES)
    assert handle.read(offset, length) == expected[offset:offset + length]


def test_segmented_reader_clamps_out_of_range_reads(split_set):
    handle = worker._create_img_info(str(split_set / SPLIT_NAMES[0]))
    assert handle.read(-1, 8) == b""
    assert handle.read(FAT12_BYTES, 8) == b""
    assert handle.read(FAT12_BYTES - 4, 8) == b"\x00" * 4
    assert handle.read(0, 0) == b""


@pytest.mark.parametrize("selected", SPLIT_NAMES)
def test_native_filesystem_mounts_from_every_segment(split_set, selected):
    fs = worker.get_filesystem_info(str(split_set / selected), 0)
    assert fs["fs_type"] == FAT12_FTYPE
    assert fs["block_count"] == 2880
    names = {a["name"] for a in worker.walk_and_extract_artifacts(
        str(split_set / selected), 0)}
    assert names >= KNOWN_FILES


def test_later_segment_examination_reports_real_results(split_set):
    response = _examine(split_set / SPLIT_NAMES[2], "full_examination")
    assert response.success, response.error
    filesystems = [r for r in response.results if r["type"] == "filesystem"]
    assert filesystems
    assert filesystems[0]["data"]["partition_offset"] == 0
    artifacts = [r for r in response.results if r["type"] == "artifacts"]
    assert artifacts
    assert artifacts[0]["artifact_count"] > 0
    assert {a["name"] for a in artifacts[0]["data"]["artifacts"]} >= KNOWN_FILES


def test_missing_first_segment_is_rejected(split_set):
    (split_set / SPLIT_NAMES[0]).unlink()
    with pytest.raises(FileNotFoundError, match="Missing first raw-image segment"):
        worker._raw_image_parts(split_set / SPLIT_NAMES[1])
    with pytest.raises(worker.EvidenceAuthError, match="Missing first raw-image segment"):
        worker._image_segment_set(split_set / SPLIT_NAMES[1])


def test_gap_in_split_set_is_rejected(split_set):
    (split_set / SPLIT_NAMES[1]).unlink()
    with pytest.raises(FileNotFoundError, match="Incomplete raw image"):
        worker._raw_image_parts(split_set / SPLIT_NAMES[2])
    with pytest.raises(worker.EvidenceAuthError, match="Incomplete raw-image segment set"):
        worker._image_segment_set(split_set / SPLIT_NAMES[2])


def test_later_segment_beyond_contiguous_set_is_rejected(split_set):
    # A contiguous .004 is absorbed into the set; a .005 with no .004 is a gap
    # and must be refused even when the caller selects the in-set .003.
    (split_set / "AURORA-SPLIT.005").write_bytes(b"\x00" * 512)
    with pytest.raises(FileNotFoundError, match="Incomplete raw image"):
        worker._raw_image_parts(split_set / SPLIT_NAMES[2])
    with pytest.raises(worker.EvidenceAuthError, match="Incomplete raw-image segment set"):
        worker._image_segment_set(split_set / SPLIT_NAMES[2])


def test_corrupt_segment_in_split_set_fails_honestly(split_set):
    corrupt = bytearray((split_set / SPLIT_NAMES[0]).read_bytes())
    corrupt[3:11] = b"CORRUPT!"
    corrupt[510:512] = b"\x00\x00"
    (split_set / SPLIT_NAMES[0]).write_bytes(corrupt)
    fs = worker.get_filesystem_info(str(split_set / SPLIT_NAMES[2]), 0)
    assert "error" in fs
    assert "Cannot determine file system type" in fs["error"]
    response = _examine(split_set / SPLIT_NAMES[2], "full_examination")
    assert not response.success
    assert "did not mount a supported filesystem" in response.error
    assert not any(r["type"] == "artifacts" for r in response.results)


def test_truncated_segment_reports_smaller_total_size(split_set):
    last = split_set / SPLIT_NAMES[2]
    last.write_bytes(last.read_bytes()[:1024])
    handle = worker._create_img_info(str(last))
    assert handle.get_size() == 2 * SEGMENT_SIZE + 1024
    assert handle.read(FAT12_BYTES - 8, 8) == b""


# ---------------------------------------------------------------------------
# EWF: segment rules and the honest unsupported/native-absence contract
# ---------------------------------------------------------------------------

def test_contiguous_ewf_segment_set_is_ordered(tmp_path):
    for name in ("disk.E01", "disk.E02", "disk.E03"):
        (tmp_path / name).touch()
    assert worker._image_segment_set(tmp_path / "disk.E02") == [
        tmp_path / "disk.E01", tmp_path / "disk.E02", tmp_path / "disk.E03",
    ]


def test_ewf_segment_beyond_e99_is_rejected(tmp_path):
    (tmp_path / "disk.EAA").touch()
    with pytest.raises(worker.EvidenceAuthError, match="beyond E99"):
        worker._image_segment_set(tmp_path / "disk.EAA")


def test_ewf_set_continued_by_eaa_is_rejected_even_from_e01(tmp_path):
    for name in ("disk.E01", "disk.E02", "disk.EAA"):
        (tmp_path / name).touch()
    with pytest.raises(worker.EvidenceAuthError, match="beyond E99"):
        worker._image_segment_set(tmp_path / "disk.E01")


def test_gapped_ewf_set_is_rejected(tmp_path):
    (tmp_path / "disk.E01").touch()
    (tmp_path / "disk.E03").touch()
    with pytest.raises(worker.EvidenceAuthError, match="Incomplete EWF segment set"):
        worker._image_segment_set(tmp_path / "disk.E03")


def test_ewf_native_decompression_is_not_validated_here(tmp_path, fat12_bytes):
    """Without pyewf an EWF name fails explicitly instead of being read raw.

    Reading compressed EWF bytes as a raw image would produce a misleading
    result, so the reader refuses. No real EWF fixture exists here, so native
    decompression remains an explicit limitation rather than a green claim.
    """
    if worker.PYEWF_AVAILABLE:
        pytest.skip("pyewf is installed but this repository has no real EWF fixture")
    image = tmp_path / "fake.E01"
    image.write_bytes(fat12_bytes)
    with pytest.raises(RuntimeError, match="pyewf"):
        worker._create_img_info(str(image))
    assert worker._image_segment_set(image) == [image]


# ---------------------------------------------------------------------------
# MBR / GPT containers parsed by native pytsk3
# ---------------------------------------------------------------------------

def test_mbr_partition_offsets_and_native_filesystem(tmp_path, fat12_bytes):
    image, offset = _mbr_image(tmp_path, fat12_bytes)
    partitions = worker.get_partitions(str(image))
    data_part = [p for p in partitions if p["offset"] == offset]
    assert len(data_part) == 1
    assert "FAT12" in data_part[0]["type"]
    assert data_part[0]["size"] == FAT12_BYTES
    assert data_part[0]["block_size"] == 512
    fs = worker.get_filesystem_info(str(image), offset)
    assert fs["fs_type"] == FAT12_FTYPE
    names = {a["name"] for a in worker.walk_and_extract_artifacts(str(image), offset)}
    assert names >= KNOWN_FILES


def test_mbr_selected_partition_offset_and_bad_offset(tmp_path, fat12_bytes):
    image, offset = _mbr_image(tmp_path, fat12_bytes)
    selected = _examine(image, "filesystem_detection", {"partition_offset": offset})
    assert selected.success, selected.error
    filesystems = [r for r in selected.results if r["type"] == "filesystem"]
    assert [r["data"]["partition_offset"] for r in filesystems] == [offset]
    assert not [r for r in selected.results if r["type"] == "partition_warning"]

    wrong = _examine(image, "filesystem_detection", {"partition_offset": 999999})
    assert not wrong.success
    assert "No partition starts at offset 999999" in wrong.error


def test_gpt_partition_offsets_and_native_filesystem(tmp_path, fat12_bytes):
    image, offset = _gpt_image(tmp_path, fat12_bytes)
    partitions = worker.get_partitions(str(image))
    data_part = [p for p in partitions if p["offset"] == offset]
    assert len(data_part) == 1
    assert data_part[0]["type"] == "IDFA FAT12"
    assert data_part[0]["size"] == FAT12_BYTES
    fs = worker.get_filesystem_info(str(image), offset)
    assert fs["fs_type"] == FAT12_FTYPE
    names = {a["name"] for a in worker.walk_and_extract_artifacts(str(image), offset)}
    assert names >= KNOWN_FILES


def test_gpt_selected_partition_is_examined_without_warnings(tmp_path, fat12_bytes):
    image, offset = _gpt_image(tmp_path, fat12_bytes)
    response = _examine(image, "file_traversal", {"partition_offset": offset})
    assert response.success, response.error
    listing = [r for r in response.results if r["type"] == "file_list"]
    assert [r["data"]["partition_offset"] for r in listing] == [offset]
    assert {a["name"] for a in listing[0]["data"]["files"]} >= KNOWN_FILES
    assert not [r for r in response.results if r["type"] == "partition_warning"]


def test_unreadable_partition_is_reported_as_incomplete_coverage(tmp_path, fat12_bytes):
    image, _ = _mbr_image(tmp_path, fat12_bytes)
    response = _examine(image, "filesystem_detection")
    assert response.success, response.error
    warnings = [r for r in response.results if r["type"] == "partition_warning"]
    assert warnings
    assert all("incomplete coverage" in r["summary"].lower() for r in warnings)
    assert warnings[0]["data"]["partition_offset"] == 0
    assert "Cannot determine file system type" in warnings[0]["data"]["error"]


# ---------------------------------------------------------------------------
# Unsupported / corrupt / encrypted data: honest error contract only
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fs_name", FS_WITHOUT_FIXTURE)
def test_filesystems_without_synthetic_fixture_fail_honestly(tmp_path, fs_name):
    """FAT16/NTFS/exFAT/ext2/3/4 have no fixture here.

    Native reader support for those filesystems is explicitly NOT validated.
    Random bytes (a stand-in for encrypted/unrecognised content) must be
    refused rather than reported as a mounted filesystem.
    """
    image = tmp_path / f"no_{fs_name.lower().replace('+', '')}_fixture.dd"
    image.write_bytes(hashlib.sha256(fs_name.encode()).digest() * 64)
    fs = worker.get_filesystem_info(str(image), 0)
    assert "error" in fs
    assert "Cannot determine file system type" in fs["error"]
    response = _examine(image, "full_examination")
    assert not response.success
    assert "did not mount a supported filesystem" in response.error
    assert not [r for r in response.results if r["type"] in ("filesystem", "artifacts")]


def test_disk_image_suffix_matrix_matches_the_reader(tmp_path):
    """Every segment name the reader resolves is also a disk-image name.

    The former hard-coded .001-.008/.E01-.E02 gate silently rejected later
    segments; it now follows the same NNN/E99 rules as segmentation.
    """
    for suffix in (".dd", ".img", ".raw", *(f".{n:03d}" for n in (1, 2, 3, 9, 99)),
                   ".e01", ".e02", ".e03", ".e99"):
        assert worker._is_disk_image(str(tmp_path / f"sample{suffix}")), suffix
    for suffix in (".00", ".000", ".e1", ".eaa", ".txt", ""):
        assert not worker._is_disk_image(str(tmp_path / f"sample{suffix}")), suffix


@pytest.mark.skipif(not LARGE_SPLIT_LAST.is_file(), reason="large split kit is not present")
def test_large_split_fat32_later_segment_is_mountable():
    """Read the committed large split set's last part; no bytes are written."""
    parts = worker._raw_image_parts(LARGE_SPLIT_LAST)
    assert [p.name for p in parts] == [
        "AURORA-BIG-SPLIT.001", "AURORA-BIG-SPLIT.002",
        "AURORA-BIG-SPLIT.003", "AURORA-BIG-SPLIT.004",
    ]
    handle = worker._create_img_info(str(LARGE_SPLIT_LAST))
    assert isinstance(handle, worker.SegmentedRawImgInfo)
    assert handle.get_size() == LARGE_SPLIT_BYTES
    assert worker.get_filesystem_info(str(LARGE_SPLIT_LAST), 0)["fs_type"] == FAT32_FTYPE


def test_corrupt_first_segment_examination_has_no_single_file_fallback(split_set):
    corrupt = bytearray((split_set / SPLIT_NAMES[0]).read_bytes())
    corrupt[510:512] = b"\x00\x00"
    (split_set / SPLIT_NAMES[0]).write_bytes(corrupt)
    response = _examine(split_set / SPLIT_NAMES[1], "filesystem_detection")
    assert not response.success
    assert response.error
    assert not [r for r in response.results if r.get("data", {}).get("single_file")]

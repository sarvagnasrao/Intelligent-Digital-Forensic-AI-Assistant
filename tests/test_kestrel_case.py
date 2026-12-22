"""The bundled Kestrel demo images are intact and read as the story says."""
import hashlib
import json
from pathlib import Path

import pytest

EVIDENCE = Path(__file__).parent / "demo_case" / "kestrel_case" / "evidence"
MANIFEST = json.loads((EVIDENCE / "image_manifest.json").read_text(encoding="utf-8"))
FOLDERS = {"KF-LT-0231": "Laptop", "RV-PHONE": "Phone"}


@pytest.mark.parametrize("stem", sorted(FOLDERS))
def test_segments_join_to_the_manifest_hash(stem):
    digest = hashlib.sha256()
    for name, info in sorted(MANIFEST[stem]["segments"].items()):
        part = EVIDENCE / FOLDERS[stem] / name
        assert part.stat().st_size == info["bytes"]
        digest.update(part.read_bytes())
    assert digest.hexdigest() == MANIFEST[stem]["sha256_full_image"]


def _walk(fs, path="/"):
    for entry in fs.open_dir(path=path):
        name = entry.info.name.name.decode("utf-8", "replace")
        if name in (".", ".."):
            continue
        meta = entry.info.meta
        is_dir = meta is not None and meta.type == 2
        yield path.rstrip("/") + "/" + name, entry
        if is_dir and meta.flags & 1:  # allocated directory
            yield from _walk(fs, path.rstrip("/") + "/" + name)


def test_laptop_image_holds_the_story_files_including_a_deleted_copy():
    pytsk3 = pytest.importorskip("pytsk3")
    from worker.main import _create_img_info

    fs = pytsk3.FS_Info(_create_img_info(str(EVIDENCE / "Laptop" / "KF-LT-0231.002")))
    found = {path: entry for path, entry in _walk(fs)}
    names = {p.rsplit("/", 1)[-1] for p in found}
    assert {"Q4_Pricing_Master.xlsx", "Q4_Pricing_Master_COPY.xlsx", "file_access_audit.log"} <= names
    deleted = [p for p, e in found.items() if e.info.meta is not None and not e.info.meta.flags & 1]
    assert any(p.endswith("Q4_Pricing_Master_COPY.xlsx") for p in deleted)

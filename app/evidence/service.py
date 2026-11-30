"""Evidence service for registration, hashing, and integrity verification."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.config import get_config
from app.evidence.models import CustodyEvent, Evidence, EvidenceHash, EvidenceStatus, EvidenceType, HashAlgorithm

if TYPE_CHECKING:
    from app.auth.models import Case


@dataclass(frozen=True)
class IntakeGroup:
    """One evidence item resolved from one or more selected source paths.

    ``source`` is the canonical path passed to ``register_evidence`` (the first
    segment of an image set), ``members`` are every selected file belonging to
    that item, and ``name`` is the default label for a bulk intake item.
    """

    source: Path
    members: tuple[Path, ...]
    name: str

    @property
    def key(self) -> str:
        """Case-insensitive identity of the canonical source on this host."""
        return os.path.normcase(str(self.source))


class EvidenceService:
    """Service for evidence management and integrity."""

    def __init__(self, session: Session):
        self.session = session
        self.config = get_config()
        self._pending_copies: dict[str, list[Path]] = {}

    @staticmethod
    def detect_file_type(path: str | Path) -> tuple[EvidenceType, str]:
        """Identify the evidence category and file format without user input.

        Disk-image containers are classified as IMAGE. Other files remain
        ORIGINAL evidence; their concrete format is recorded as a MIME type.
        A few common signatures supplement the filename-based MIME guess.
        """
        file_path = Path(path)
        extension = file_path.suffix.lower()
        disk_image_extensions = {
            ".001", ".002", ".003", ".004", ".005", ".006", ".007", ".008",
            ".dd", ".img", ".raw", ".e01", ".e02", ".e03", ".iso",
            ".aff", ".vmdk", ".vhd", ".vhdx", ".vdi",
        }
        if extension in disk_image_extensions:
            mime_type = "application/x-ewf" if extension.startswith(".e") else "application/x-raw-disk-image"
            return EvidenceType.IMAGE, mime_type

        guessed_mime, _ = mimetypes.guess_type(file_path.name)
        mime_type = guessed_mime or "application/octet-stream"
        try:
            with file_path.open("rb") as handle:
                signature = handle.read(16)
            if signature.startswith(b"%PDF-"):
                mime_type = "application/pdf"
            elif signature.startswith(b"\x89PNG\r\n\x1a\n"):
                mime_type = "image/png"
            elif signature.startswith(b"\xff\xd8\xff"):
                mime_type = "image/jpeg"
            elif signature.startswith((b"GIF87a", b"GIF89a")):
                mime_type = "image/gif"
            elif signature.startswith(b"SQLite format 3\x00"):
                mime_type = "application/vnd.sqlite3"
            elif signature.startswith(b"PK\x03\x04"):
                # Keep the more specific OOXML type where the extension tells
                # us which package was detected.
                mime_type = guessed_mime if guessed_mime and guessed_mime.startswith("application/vnd.") else "application/zip"
            elif signature.startswith(b"MZ"):
                mime_type = "application/vnd.microsoft.portable-executable"
            elif signature.startswith(b"\x7fELF"):
                mime_type = "application/x-elf"
        except OSError:
            # The registration path reports missing/unreadable files with its
            # normal validation error; detection itself remains non-fatal.
            pass
        return EvidenceType.ORIGINAL, mime_type

    def _generate_evidence_id(self, case_id: int) -> str:
        """Generate next evidence ID for case (E001, E002, ...)."""
        stmt = select(Evidence).where(Evidence.case_id == case_id).order_by(Evidence.id.desc())
        last = self.session.execute(stmt).scalars().first()
        if last and last.evidence_id.startswith("E"):
            try:
                num = int(last.evidence_id[1:])
                return f"E{num + 1:03d}"
            except ValueError:
                pass
        return "E001"

    @staticmethod
    def _split_image_parts(path: Path) -> list[Path]:
        """Return every consecutive numbered raw-image segment as one image.

        The user may browse to any segment, so normalize .002/.003/etc. back
        to .001 rather than silently registering only the selected fragment.
        """
        # An EAA-style segment is never a valid selection: the real first segment
        # is the numeric E01 sibling with the same base name. path.stem for
        # "image.EAA" is "image.EAA" (not "image"), so derive the base name by
        # capturing it from the filename and append ".e01" to get the first
        # numeric segment's name; compare it case-insensitively against siblings.
        extended = re.fullmatch(r"(.+)\.e[a-z][a-z0-9]", path.name, re.IGNORECASE)
        if extended and any(
            p.is_file() and p.name.casefold() == (extended.group(1) + ".e01").casefold()
            for p in path.parent.iterdir()
        ):
            raise ValueError("EWF segments beyond E99 are not supported")
        ewf = re.fullmatch(r"(.+)\.e(\d{2})", path.name, re.IGNORECASE)
        if ewf:
            stem = ewf.group(1)
            parts_by_number = {}
            for candidate in path.parent.iterdir():
                match = re.fullmatch(re.escape(stem) + r"\.e(\d{2})", candidate.name, re.IGNORECASE)
                if match and candidate.is_file():
                    number = int(match.group(1))
                    if number < 1 or number in parts_by_number:
                        raise ValueError(f"Ambiguous EWF segment: {candidate.name}")
                    parts_by_number[number] = candidate
            if not parts_by_number or sorted(parts_by_number) != list(range(1, max(parts_by_number) + 1)):
                raise FileNotFoundError(f"Incomplete EWF segment set for {path.name}")
            # EWF also supports EAA and later segments; do not silently truncate.
            if any(p.is_file() and re.fullmatch(re.escape(stem) + r"\.e[a-z][a-z0-9]", p.name, re.IGNORECASE)
                   for p in path.parent.iterdir()):
                raise ValueError("EWF segments beyond E99 are not supported")
            return [parts_by_number[n] for n in sorted(parts_by_number)]
        match = re.search(r"\.(\d{3})$", path.name)
        if not match:
            return [path]
        selected_part = int(match.group(1))
        if selected_part < 1:
            return [path]
        first = path.with_suffix(".001")
        if not first.is_file():
            raise FileNotFoundError(
                f"Segmented raw image part {path.name} was selected, but its first segment "
                f"{first.name} is missing. Select the complete image set."
            )
        parts = []
        index = 1
        while True:
            part = first.with_suffix(f".{index:03d}")
            if not part.is_file():
                break
            parts.append(part)
            index += 1
        # Scan with a regex rather than glob(): a segment stem containing glob
        # metacharacters (e.g. "[" or "?") would be read as a pattern and a real
        # gap could be missed. Ignorecase preserves Windows glob semantics.
        later_pattern = re.compile(re.escape(first.stem) + r"\.(\d{3})$", re.IGNORECASE)
        later_parts = [
            candidate for candidate in first.parent.iterdir()
            if candidate.is_file()
            and (match := later_pattern.fullmatch(candidate.name))
            and int(match.group(1)) > len(parts)
        ]
        if later_parts:
            missing = first.with_suffix(f".{len(parts) + 1:03d}").name
            raise FileNotFoundError(
                f"Segmented raw image has a gap: expected {missing} before "
                f"{min(later_parts, key=lambda item: item.name).name}."
            )
        if selected_part > len(parts):
            raise FileNotFoundError(
                f"Segmented raw image is incomplete: expected {first.name} through "
                f".{selected_part:03d}, but a segment is missing."
            )
        return parts

    def _remove_unregistered_copy(self, stored_path: str) -> None:
        """Remove only the copy created for a registration that failed to save."""
        root = Path(self.config.worker.evidence_root_windows).resolve()
        parts = self._pending_copies.pop(stored_path, [])
        for part in parts:
            try:
                if part.resolve().is_relative_to(root):
                    part.unlink(missing_ok=True)
            except OSError:
                # The database error is the actionable failure; leave any copy
                # we cannot safely remove in place rather than touch a source.
                continue

    def discard_unregistered_copy(self, evidence: Evidence) -> None:
        """Remove a managed copy whose database registration did not commit.

        ``register_evidence`` cleans up its own in-call failures. A later commit
        by the caller (single-item intake) or by this service (bulk intake) can
        still fail after the copy exists; only files registered as pending by
        this service instance are removed, never a source or a pre-existing
        destination.
        """
        if evidence is not None and evidence.stored_path:
            self._remove_unregistered_copy(evidence.stored_path)

    def _copy_to_case_store(self, source_path: str, case_id: int, evidence_id: str,
                            progress_callback=None) -> str:
        """Copy evidence file to case storage directory.

        Destinations are created exclusively and never overwrite existing files.
        Failures remove only files created by this call; after a process crash,
        an orphan blocks reuse rather than being overwritten.
        """
        source = Path(source_path)
        if not source.exists():
            raise FileNotFoundError(f"Source file not found: {source_path}")
        sources = self._split_image_parts(source)
        source = sources[0]

        dest_dir = Path(self.config.worker.evidence_root_windows) / str(case_id)
        dest_dir.mkdir(parents=True, exist_ok=True)

        # Preserve numbered raw-image segments together as one evidence item.
        ext = source.suffix
        dest_path = dest_dir / f"{evidence_id}{ext}"
        if any(p.stem.casefold() == evidence_id.casefold() for p in dest_dir.iterdir()):
            raise FileExistsError(f"Evidence destination already exists for {evidence_id}")
        if any(item.resolve() == dest_path.resolve() for item in sources):
            raise ValueError("Source is already at the destination; use reference-only intake")

        # Copy in chunks
        chunk_size = self.config.forensics.chunk_size_bytes
        total = sum(item.stat().st_size for item in sources)
        copied = 0
        created = []
        try:
            for index, item in enumerate(sources, 1):
                target = dest_dir / f"{evidence_id}{item.suffix}"
                with open(item, "rb") as src, open(target, "xb") as dst:
                    created.append(target)
                    while chunk := src.read(chunk_size):
                        dst.write(chunk)
                        copied += len(chunk)
                        if progress_callback:
                            progress_callback(f"Copying image segment {index}/{len(sources)}", copied, total)
        except BaseException:
            for target in created:
                target.unlink(missing_ok=True)
            raise

        self._pending_copies[str(dest_path)] = created
        return str(dest_path)

    def _calculate_hashes(self, file_path: str, algorithms: list[HashAlgorithm],
                          progress_callback=None) -> dict[HashAlgorithm, str]:
        """Calculate hashes for a file using streaming."""
        hashes = {algo: hashlib.new(algo.value) for algo in algorithms}
        chunk_size = self.config.forensics.chunk_size_bytes
        parts = self._split_image_parts(Path(file_path))
        total = sum(item.stat().st_size for item in parts)
        processed = 0
        for index, part in enumerate(parts, 1):
            with open(part, "rb") as f:
                while chunk := f.read(chunk_size):
                    for h in hashes.values():
                        h.update(chunk)
                    processed += len(chunk)
                    if progress_callback:
                        progress_callback(f"Hashing image segment {index}/{len(parts)}", processed, total)

        return {algo: h.hexdigest() for algo, h in hashes.items()}

    def register_evidence(
        self,
        case_id: int,
        name: str,
        source_path: str,
        evidence_type: EvidenceType | None = None,
        description: str | None = None,
        registered_by: User = None,
        copy_to_store: bool = True,
        reference_hashes: dict[HashAlgorithm, str] | None = None,
        progress_callback=None,
    ) -> Evidence:
        """Register new evidence item."""
        # Verify case exists
        from app.auth.models import Case
        from app.auth.service import AuthService
        case = self.session.get(Case, case_id)
        if not case:
            raise ValueError(f"Case {case_id} not found")
        
        # Check write permission
        auth_service = AuthService(self.session)
        if not auth_service.user_can_write_case(registered_by, case_id):
            raise PermissionError("Read-only users cannot register evidence")

        # Verify source file exists
        source = Path(source_path)
        if not source.exists():
            raise FileNotFoundError(f"Source file not found: {source_path}")
        source_parts = self._split_image_parts(source)
        source = source_parts[0]
        source_path = str(source)
        detected_type, detected_mime = self.detect_file_type(source)

        # Generate evidence ID
        evidence_id = self._generate_evidence_id(case_id)

        # Validate supplied references before copying anything; never silently ignore one.
        references = {}
        for algorithm, value in (reference_hashes or {}).items():
            try:
                algorithm = HashAlgorithm(algorithm)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Unsupported reference hash algorithm: {algorithm}") from exc
            expected = hashlib.new(algorithm.value).digest_size * 2
            if not isinstance(value, str) or len(value.strip()) != expected or any(
                c not in "0123456789abcdefABCDEF" for c in value.strip()
            ):
                raise ValueError(f"Invalid {algorithm.value.upper()} reference hash")
            references[algorithm] = value.strip()
        reference_hashes = references

        algorithms = list(dict.fromkeys(
            [HashAlgorithm(a) for a in self.config.forensics.hash_algorithms] + list(references)
        ))

        # Copy to case store if requested. The destination-existence check in
        # ``_copy_to_case_store`` runs before any hashing, so an orphan or an
        # existing copy blocks reuse rather than being overwritten.
        stored_path = None
        copy_matches = True
        source_hashes: dict[HashAlgorithm, str] | None = None
        if copy_to_store:
            stored_path = self._copy_to_case_store(
                source_path, case_id, evidence_id, progress_callback
            )
            hash_path = stored_path
        else:
            hash_path = source_path

        try:
            # Get file info
            try:
                stored_parts = self._split_image_parts(Path(hash_path))
                size_bytes = sum(item.stat().st_size for item in stored_parts)
                mime_type = detected_mime
                ext = source.suffix.lower()
                # A separate streaming pass over a different path: the stored
                # destination is hashed independently of the source.
                calculated_hashes = self._calculate_hashes(hash_path, algorithms, progress_callback)
                if copy_to_store:
                    # Independently hash the original source as well, then
                    # compare it with the destination before registration can
                    # succeed (P01-04 / INTEG-01). Hashing the source after the
                    # copy still catches a change made mid-copy: the copy holds
                    # the pre-change bytes while the source now holds new ones.
                    source_hashes = self._calculate_hashes(
                        source_path, algorithms, progress_callback
                    )
                    copy_matches = source_hashes == calculated_hashes
            except BaseException:
                if stored_path:
                    self._remove_unregistered_copy(stored_path)
                raise

            # Create evidence record
            evidence = Evidence(
                evidence_id=evidence_id,
                case_id=case_id,
                name=name,
                description=description,
                evidence_type=detected_type,
                source_path=source_path,
                stored_path=stored_path,
                size_bytes=size_bytes,
                mime_type=mime_type,
                extension=ext,
                status=EvidenceStatus.REGISTERED,
                registered_by_id=registered_by.id if registered_by else 1,
            )
            self.session.add(evidence)
            try:
                self.session.flush()
            except Exception:
                self.session.rollback()
                if stored_path:
                    self._remove_unregistered_copy(stored_path)
                raise

            # Store hash records
            now = datetime.now(timezone.utc)
            author_id = registered_by.id if registered_by else 1
            # A source/destination mismatch is an intake failure even when no
            # external manifest was supplied to compare against.
            intake_mismatch = not copy_matches
            for algo, hash_value in calculated_hashes.items():
                supplied = (reference_hashes or {}).get(algo)
                if supplied:
                    # A hash from the evidence bag was supplied. It must stay the
                    # reference, because that is what later verifications - and the
                    # laboratory - compare against. Storing the value IDFA computed
                    # instead would make the next check compare the file with
                    # itself and quietly report a pass.
                    matched = hash_value.lower() == supplied.strip().lower()
                    intake_mismatch = intake_mismatch or not matched
                    self.session.add(EvidenceHash(
                        evidence_id=evidence.id,
                        algorithm=algo,
                        hash_value=supplied.strip(),
                        is_reference=True,
                        calculated_by_id=author_id,
                        verified_at=now,
                        verified_by_id=author_id,
                        match_result=matched,
                    ))
                    self.session.add(EvidenceHash(
                        evidence_id=evidence.id,
                        algorithm=algo,
                        hash_value=hash_value,
                        is_reference=False,
                        calculated_by_id=author_id,
                    ))
                else:
                    # No manifest: the independent source digest is the baseline
                    # that later integrity checks are compared against, not a
                    # digest of the copy we just made. On a faithful copy they are
                    # identical; on a mismatch the source still wins. Reference-only
                    # intake has no separate source pass, so the (source) hash above
                    # is the baseline exactly as before.
                    baseline = (
                        source_hashes[algo]
                        if source_hashes is not None
                        else hash_value
                    )
                    self.session.add(EvidenceHash(
                        evidence_id=evidence.id,
                        algorithm=algo,
                        hash_value=baseline,
                        is_reference=True,
                        calculated_by_id=author_id,
                    ))

            if reference_hashes:
                # The record should say at once that the copy does not match the
                # bag, rather than waiting for someone to run a verification.
                evidence.status = (
                    EvidenceStatus.INTEGRITY_FAILED if intake_mismatch
                    else EvidenceStatus.INTEGRITY_VERIFIED
                )
            elif not copy_matches:
                evidence.status = EvidenceStatus.INTEGRITY_FAILED

            # Custody event. The independent source and destination digests are
            # additive metadata: proving the two separate hashing passes and their
            # comparison needs no schema change or migration (P01-04).
            intake_metadata = {
                "copy_to_store": copy_to_store,
                "copy_integrity": "match" if copy_matches else "mismatch",
            }
            if copy_to_store:
                intake_metadata["source_hashes"] = {
                    algo.value: source_hashes[algo] for algo in algorithms
                }
                intake_metadata["destination_hashes"] = {
                    algo.value: calculated_hashes[algo] for algo in algorithms
                }
            custody = CustodyEvent(
                evidence_id=evidence.id,
                event_type="registered",
                description=f"Evidence registered: {name}",
                performed_by_id=registered_by.id if registered_by else 1,
                source_location=source_path,
                destination_location=stored_path,
                tool_used="idfa_evidence_service",
                metadata_json=json.dumps(intake_metadata),
            )
            self.session.add(custody)

            if copy_to_store and not copy_matches:
                mismatched = [
                    algo.value for algo in algorithms
                    if source_hashes[algo].lower() != calculated_hashes[algo].lower()
                ]
                self.session.add(CustodyEvent(
                    evidence_id=evidence.id,
                    event_type="copy_integrity_failed",
                    description=(
                        "Stored copy did not independently match the source at intake"
                        + (f" ({', '.join(mismatched)})" if mismatched else "")
                    ),
                    performed_by_id=registered_by.id if registered_by else 1,
                    source_location=source_path,
                    destination_location=stored_path,
                    tool_used="idfa_evidence_service",
                    metadata_json=json.dumps({
                        "reason": "digest_mismatch",
                        "mismatched_algorithms": mismatched,
                        "source_hashes": {a.value: source_hashes[a] for a in algorithms},
                        "destination_hashes": {a.value: calculated_hashes[a] for a in algorithms},
                    }),
                ))
                # Remove only the copy this registration just created. The
                # original acquisition source is never touched (P01-04).
                self._remove_unregistered_copy(stored_path)

            # Keep the general audit trail alongside the evidence-specific custody
            # record, in the same transaction as registration.
            from app.audit.service import AuditService

            try:
                audit = AuditService(self.session)
                audit.log_evidence_register(
                    registered_by,
                    case_id,
                    evidence.id,
                    {"evidence_ref": evidence.evidence_id, "name": evidence.name,
                     "type": evidence.evidence_type.value, "status": evidence.status.value,
                     "copy_integrity": "match" if copy_matches else "mismatch"},
                )
                if copy_to_store and not copy_matches:
                    audit.log_event(
                        event_type="evidence",
                        action="copy_integrity_failed",
                        result="failure",
                        user=registered_by,
                        case_id=case_id,
                        target_type="evidence",
                        target_id=evidence.id,
                        details={"evidence_ref": evidence.evidence_id,
                                 "source": source_path, "destination": stored_path,
                                 "status": evidence.status.value},
                    )
                self.session.flush()
            except Exception:
                self.session.rollback()
                if stored_path:
                    self._remove_unregistered_copy(stored_path)
                raise
            return evidence
        except BaseException:
            try:
                self.session.rollback()
            finally:
                if stored_path:
                    self._remove_unregistered_copy(stored_path)
            raise

    def verify_integrity(self, evidence_id: int, verified_by: User,
                         progress_callback=None) -> dict[HashAlgorithm, bool]:
        """Verify evidence integrity against reference hashes."""
        evidence = self.session.get(Evidence, evidence_id)
        if not evidence:
            raise ValueError(f"Evidence {evidence_id} not found")
        from app.auth.models import Case
        from app.auth.service import AuthService

        case = self.session.get(Case, evidence.case_id)
        if case is None or case.archived_at is not None:
            raise PermissionError("Archived cases cannot verify evidence")
        actor = self.session.get(User, getattr(verified_by, "id", None))
        if actor is None or not AuthService(self.session).user_can_write_case(actor, evidence.case_id):
            raise PermissionError("An active case writer is required")

        hash_path = evidence.stored_path or evidence.source_path
        if not hash_path or not Path(hash_path).exists():
            raise FileNotFoundError(f"Evidence file not found: {hash_path}")

        # Get reference hashes
        ref_hashes = {}
        for h in evidence.hashes:
            if h.is_reference:
                ref_hashes[h.algorithm] = h.hash_value

        if not ref_hashes:
            raise ValueError("No reference hashes found for verification")

        # Calculate current hashes
        algorithms = list(ref_hashes.keys())
        if progress_callback:
            progress_callback("Preparing integrity verification", 0, 1)
        current_hashes = self._calculate_hashes(hash_path, algorithms, progress_callback)

        # Compare and record verification
        results = {}
        for algo, current_hash in current_hashes.items():
            ref_hash = ref_hashes[algo]
            match = current_hash.lower() == ref_hash.lower()
            results[algo] = match

            # Update or create verification record
            ref_record = next((h for h in evidence.hashes if h.algorithm == algo and h.is_reference), None)
            if ref_record:
                ref_record.verified_at = datetime.now(timezone.utc)
                ref_record.verified_by_id = verified_by.id
                ref_record.match_result = match
            else:
                # Create new verification record
                verify_record = EvidenceHash(
                    evidence_id=evidence.id,
                    algorithm=algo,
                    hash_value=current_hash,
                    is_reference=False,
                    calculated_by_id=verified_by.id,
                    verified_against_id=next(h.id for h in evidence.hashes if h.algorithm == algo and h.is_reference),
                    verified_at=datetime.now(timezone.utc),
                    verified_by_id=verified_by.id,
                    match_result=match,
                )
                self.session.add(verify_record)

        # Update evidence status
        all_match = all(results.values())
        evidence.status = EvidenceStatus.INTEGRITY_VERIFIED if all_match else EvidenceStatus.INTEGRITY_FAILED

        # Custody event
        custody = CustodyEvent(
            evidence_id=evidence.id,
            event_type="verified",
            description=f"Integrity verification: {'PASSED' if all_match else 'FAILED'}",
            performed_by_id=verified_by.id,
            tool_used="idfa_hash_verification",
            metadata_json=str({"results": {a.value: m for a, m in results.items()}}),
        )
        self.session.add(custody)

        from app.audit.service import AuditService

        AuditService(self.session).log_evidence_verify(
            verified_by,
            evidence.case_id,
            evidence.id,
            {algorithm.value: matched for algorithm, matched in results.items()},
        )

        self.session.flush()
        return results

    def archive_evidence(self, evidence_id: int, performed_by: User) -> bool:
        """Remove evidence from active workflows while preserving its record."""
        evidence = self.get_evidence_by_id(evidence_id)
        if not evidence or evidence.status == EvidenceStatus.ARCHIVED:
            return False
        from app.auth.service import AuthService
        auth_service = AuthService(self.session)
        if not auth_service.user_can_write_case(performed_by, evidence.case_id):
            raise PermissionError("Read-only users cannot archive evidence")
        previous_status = evidence.status.value
        evidence.status = EvidenceStatus.ARCHIVED
        self.session.add(CustodyEvent(
            evidence_id=evidence.id,
            event_type="archived",
            description=f"Evidence archived from active case workflows (previous status: {previous_status})",
            performed_by_id=performed_by.id,
            source_location=evidence.stored_path or evidence.source_path,
            tool_used="idfa_evidence_service",
            metadata_json=json.dumps({"previous_status": previous_status}),
        ))
        from app.audit.service import AuditService
        AuditService(self.session).log_event(
            event_type="evidence", action="archive", result="success",
            user=performed_by, case_id=evidence.case_id,
            target_type="evidence", target_id=evidence.id,
            details={"evidence_ref": evidence.evidence_id, "name": evidence.name},
        )
        self.session.flush()
        return True

    def restore_evidence(self, evidence_id: int, performed_by: User) -> bool:
        """Restore an archived evidence record to its prior workflow status."""
        import json
        evidence = self.get_evidence_by_id(evidence_id)
        if not evidence or evidence.status != EvidenceStatus.ARCHIVED:
            return False
        from app.auth.service import AuthService
        auth_service = AuthService(self.session)
        if not auth_service.user_can_write_case(performed_by, evidence.case_id):
            raise PermissionError("Read-only users cannot restore evidence")
        # The custody_events relationship has no guaranteed order. Query the
        # newest archive event explicitly so a repeated archive/restore cycle
        # restores the status recorded by the most recent archive, not an
        # older one from an arbitrary relationship order.
        archive_event = self.session.execute(
            select(CustodyEvent).where(
                CustodyEvent.evidence_id == evidence.id,
                CustodyEvent.event_type == "archived",
            ).order_by(CustodyEvent.performed_at.desc(), CustodyEvent.id.desc())
        ).scalars().first()
        prior = EvidenceStatus.REGISTERED
        if archive_event and archive_event.metadata_json:
            try:
                prior = EvidenceStatus(json.loads(archive_event.metadata_json).get("previous_status", "registered"))
            except (ValueError, TypeError):
                pass
        evidence.status = prior
        self.session.add(CustodyEvent(
            evidence_id=evidence.id,
            event_type="restored",
            description=f"Evidence restored to active case workflows (status: {prior.value})",
            performed_by_id=performed_by.id,
            source_location=evidence.stored_path or evidence.source_path,
            tool_used="idfa_evidence_service",
        ))
        from app.audit.service import AuditService
        AuditService(self.session).log_event(
            event_type="evidence", action="restore", result="success",
            user=performed_by, case_id=evidence.case_id,
            target_type="evidence", target_id=evidence.id,
            details={"evidence_ref": evidence.evidence_id, "name": evidence.name},
        )
        self.session.flush()
        return True

    def get_evidence_by_id(self, evidence_id: int) -> Evidence | None:
        return self.session.get(Evidence, evidence_id)

    def get_evidence_by_case(
        self, case_id: int, *, include_removed: bool = False
    ) -> list[Evidence]:
        """Evidence registered to a case, newest last.

        Removed items are tombstones: they stay queryable for the case record
        but are hidden from normal lists, the examination picker and reports.
        """
        stmt = select(Evidence).where(Evidence.case_id == case_id)
        if not include_removed:
            stmt = stmt.where(Evidence.removed_at.is_(None))
        return list(self.session.execute(stmt.order_by(Evidence.id)).scalars().all())

    # ------------------------------------------------------------ bulk intake
    # A folder can hold ordinary files and the numbered segments of a forensic
    # image. The mapping from selected paths to evidence items is resolved once,
    # here, so the dialog and the service agree on what "one item" means. These
    # helpers never write to a source path.
    @staticmethod
    def _intake_identity(path: str | Path) -> str:
        """Host-normalised identity used to deduplicate selected sources."""
        return os.path.normcase(os.path.abspath(os.fspath(path)))

    @staticmethod
    def _is_link(path: Path) -> bool:
        """True for symlinks/junctions, which are never followed at intake."""
        if path.is_symlink():
            return True
        try:
            attributes = path.lstat().st_file_attributes
        except (AttributeError, OSError):
            return False
        return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))

    @staticmethod
    def _intake_name(source: Path) -> str:
        """Default label: a segment set is named after the image, not .001/.E01."""
        if (re.fullmatch(r".+\.e\d{2}", source.name, re.IGNORECASE)
                or re.fullmatch(r".+\.\d{3}", source.name)):
            return source.stem
        return source.name

    @staticmethod
    def _canonical_intake_path(path: Path) -> tuple[Path, list[Path]]:
        """Resolve a selected path to its complete, canonical segment set.

        Incomplete sets and EWF ambiguity are raised here, before any copy or
        database write, so the batch can report them as per-item failures.
        """
        raw = re.fullmatch(r".+\.(\d{3})", path.name)
        if (re.fullmatch(r".+\.e\d{2}", path.name, re.IGNORECASE)
                or (raw is not None and int(raw.group(1)) > 0)):
            parts = EvidenceService._split_image_parts(path)
            return parts[0], parts
        return path, [path]

    @staticmethod
    def plan_intake(
        paths: Iterable[str | Path],
    ) -> tuple[list[IntakeGroup], list[dict[str, str]]]:
        """Group selected paths into evidence items; report every exclusion.

        Only files that are members of the *same* numbered image set are
        grouped. Files that happen to share a stem stay separate, links are not
        followed, and a later segment cannot become an item on its own.
        """
        groups: dict[str, IntakeGroup] = {}
        order: list[str] = []
        issues: list[dict[str, str]] = []
        seen: set[str] = set()
        fingerprints: set[tuple[int, int]] = set()
        for value in paths:
            path = Path(os.path.abspath(os.fspath(value)))
            identity = EvidenceService._intake_identity(path)
            if identity in seen:
                issues.append({
                    "path": str(path),
                    "status": "skipped",
                    "reason": "Duplicate selection; the same source is registered once",
                })
                continue
            seen.add(identity)
            if not path.is_file():
                issues.append({
                    "path": str(path),
                    "status": "skipped",
                    "reason": "Not a file on disk; directories and missing paths are ignored",
                })
                continue
            if EvidenceService._is_link(path):
                issues.append({
                    "path": str(path),
                    "status": "skipped",
                    "reason": "Links and reparse points are not followed at intake",
                })
                continue
            try:
                info = path.stat()
                fingerprint = (info.st_dev, info.st_ino)
                if fingerprint[1]:
                    if fingerprint in fingerprints:
                        issues.append({
                            "path": str(path),
                            "status": "skipped",
                            "reason": "Duplicate selection (the same file via another link)",
                        })
                        continue
                    fingerprints.add(fingerprint)
            except OSError:
                pass  # identity by path is still available
            try:
                source, members = EvidenceService._canonical_intake_path(path)
            except (OSError, ValueError) as exc:
                issues.append({"path": str(path), "status": "failed", "reason": str(exc)})
                continue
            source = Path(os.path.abspath(os.fspath(source)))
            key = EvidenceService._intake_identity(source)
            if key in groups:
                existing = groups[key]
                merged = list(dict.fromkeys((*existing.members, *members)))
                groups[key] = IntakeGroup(existing.source, tuple(merged), existing.name)
                continue
            order.append(key)
            groups[key] = IntakeGroup(
                source, tuple(members), EvidenceService._intake_name(source)
            )
        return [groups[key] for key in order], issues

    def _registered_source_keys(self, case_id: int) -> dict[str, Evidence]:
        """Sources already on record for a case, removed items included."""
        known: dict[str, Evidence] = {}
        for item in self.get_evidence_by_case(case_id, include_removed=True):
            for value in (item.source_path, item.stored_path):
                if value:
                    known.setdefault(self._intake_identity(Path(value)), item)
        return known

    @staticmethod
    def _reference_hashes_of(evidence: Evidence) -> dict[HashAlgorithm, str]:
        return {
            item.algorithm: item.hash_value.lower()
            for item in evidence.hashes
            if item.is_reference and item.hash_value
        }

    def _duplicate_content_of(self, evidence: Evidence) -> Evidence | None:
        """Another case item with the same reference digest, if one exists.

        Content duplicates are flagged, never silently merged: two identical
        files from different acquisition paths remain two audit-able records.
        """
        # A failed intake may hold a reference that does not describe its bytes;
        # comparing that value would produce a false duplicate claim.
        if evidence.status == EvidenceStatus.INTEGRITY_FAILED:
            return None
        mine = self._reference_hashes_of(evidence)
        if not mine:
            return None
        for other in self.get_evidence_by_case(evidence.case_id, include_removed=True):
            if other.id == evidence.id or other.status == EvidenceStatus.INTEGRITY_FAILED:
                continue
            theirs = self._reference_hashes_of(other)
            if any(algo in theirs and theirs[algo] == value for algo, value in mine.items()):
                return other
        return None

    @staticmethod
    def _audit_bulk_item(
        service: EvidenceService, *, user: User | None, case_id: int,
        action: str, result: str, details: dict[str, object],
        target_id: int | None = None, error_message: str | None = None,
    ) -> None:
        from app.audit.service import AuditService

        AuditService(service.session).log_event(
            event_type="evidence", action=action, result=result,
            user=user, case_id=case_id, target_type="evidence",
            target_id=target_id, details=details, error_message=error_message,
        )

    def bulk_register(
        self,
        case_id: int,
        paths: Iterable[str | Path],
        *,
        name: str | None = None,
        description: str | None = None,
        copy_to_store: bool = True,
        registered_by: User | None = None,
        reference_hashes: dict[HashAlgorithm, str] | None = None,
        progress_callback=None,
    ) -> dict[str, object]:
        """Register a folder/multi-file selection with explicit partial results.

        Each planned item is registered in its own transaction: one failure can
        never roll back an earlier success, and every item - including skips -
        writes a bulk audit entry next to the normal registration trail. The
        sequential per-item hashing/copy checks of ``register_evidence`` (P01-04)
        are used unchanged.
        """
        from app.auth.models import Case
        from app.auth.service import AuthService

        case = self.session.get(Case, case_id)
        if case is None:
            raise ValueError(f"Case {case_id} not found")
        if case.archived_at is not None:
            raise PermissionError("Archived cases cannot register evidence")
        if not AuthService(self.session).user_can_write_case(registered_by, case_id):
            raise PermissionError("Read-only users cannot register evidence")

        requested = list(paths)
        groups, issues = self.plan_intake(requested)
        if len(groups) > 1 and reference_hashes:
            raise ValueError(
                "A known hash cannot be applied to multiple items; "
                "add it to each item separately after registration."
            )

        actor_id = getattr(registered_by, "id", None) or 1
        known = self._registered_source_keys(case_id)
        results: dict[str, object] = {
            "requested": len(requested),
            "groups": len(groups),
            "registered": [],
            "skipped": [],
            "failed": [],
            "items": [],
            "registered_count": 0,
            "skipped_count": 0,
            "failed_count": 0,
        }

        def record(entry: dict[str, object], bucket: str) -> None:
            results["items"].append(entry)  # type: ignore[union-attr]
            results[bucket].append(entry)  # type: ignore[union-attr]
            results[f"{bucket}_count"] += 1  # type: ignore[operator]

        def audit(entry: dict[str, object], *, result: str) -> None:
            try:
                self._audit_bulk_item(
                    self, user=registered_by, case_id=case_id,
                    action="bulk_register", result=result,
                    details={
                        "path": entry.get("path"),
                        "status": entry.get("status"),
                        "evidence_ref": entry.get("evidence_ref"),
                        "reason": entry.get("detail"),
                        "selected_paths": entry.get("selected_paths", []),
                    },
                    target_id=entry.get("evidence_pk"),
                    error_message=str(entry.get("detail")) if result == "failure" else None,
                )
                self.session.commit()
            except Exception:
                # An audit failure must not turn a successfully committed
                # registration into a reported failure.
                self.session.rollback()

        for issue in issues:
            status = issue["status"]
            entry: dict[str, object] = {
                "path": issue["path"],
                "status": status,
                "detail": issue["reason"],
                "evidence_id": None,
                "evidence_ref": None,
                "evidence_pk": None,
            }
            record(entry, "skipped" if status == "skipped" else "failed")
            audit(entry, result="skipped" if status == "skipped" else "failure")

        for index, group in enumerate(groups, 1):
            keys = [self._intake_identity(part) for part in group.members]
            already = next((known[key] for key in keys if key in known), None)
            selected = [str(part) for part in group.members]
            if already is not None:
                entry = {
                    "path": str(group.source),
                    "status": "skipped",
                    "detail": f"Already registered as {already.evidence_id}",
                    "evidence_id": already.evidence_id,
                    "evidence_ref": already.evidence_id,
                    "evidence_pk": already.id,
                    "selected_paths": selected,
                }
                record(entry, "skipped")
                audit(entry, result="skipped")
                continue

            def report(message, current, total, _index=index, _group=group):
                if progress_callback:
                    progress_callback(
                        f"{_index}/{len(groups)} · {_group.source.name} · {message}",
                        current, total,
                    )

            item = None
            try:
                item = self.register_evidence(
                    case_id=case_id,
                    name=name if len(groups) == 1 and name else group.name,
                    source_path=str(group.source),
                    description=description,
                    registered_by=registered_by,
                    copy_to_store=copy_to_store,
                    reference_hashes=reference_hashes,
                    progress_callback=report,
                )
                duplicate = self._duplicate_content_of(item)
                integrity_failed = item.status == EvidenceStatus.INTEGRITY_FAILED
                outcome = (
                    "registered_integrity_failed" if integrity_failed else "registered"
                )
                detail = f"{item.evidence_id} ({item.status.value.replace('_', ' ')})"
                if duplicate is not None:
                    detail += f"; identical content to {duplicate.evidence_id}"
                    self.session.add(CustodyEvent(
                        evidence_id=item.id,
                        event_type="duplicate_content",
                        description=(
                            f"Byte-identical to {duplicate.evidence_id}; "
                            "both records and their sources are kept"
                        ),
                        performed_by_id=actor_id,
                        source_location=str(group.source),
                        destination_location=item.stored_path,
                        tool_used="idfa_evidence_service",
                        metadata_json=json.dumps({
                            "duplicate_of": duplicate.evidence_id,
                            "duplicate_of_id": duplicate.id,
                        }),
                    ))
                self.session.add(CustodyEvent(
                    evidence_id=item.id,
                    event_type="bulk_intake_item",
                    description=f"Bulk intake {index}/{len(groups)}: {detail}",
                    performed_by_id=actor_id,
                    source_location=str(group.source),
                    destination_location=item.stored_path,
                    tool_used="idfa_evidence_service",
                    metadata_json=json.dumps({
                        "batch_index": index,
                        "batch_total": len(groups),
                        "selected_paths": selected,
                        "canonical_source": str(group.source),
                        "outcome": outcome,
                        "duplicate_of": duplicate.evidence_id if duplicate else None,
                    }),
                ))
                # Persist the registration before its audit entry: an audit
                # error must never undo an evidence copy that is already safe.
                self.session.commit()
                entry = {
                    "path": str(group.source),
                    "status": outcome,
                    "detail": detail,
                    "evidence_id": item.evidence_id,
                    "evidence_ref": item.evidence_id,
                    "evidence_pk": item.id,
                    "selected_paths": selected,
                    "duplicate_of": duplicate.evidence_id if duplicate else None,
                }
                audit(entry, result="failure" if integrity_failed else "success")
                for key in keys:
                    known.setdefault(key, item)
                record(entry, "registered")
            except Exception as exc:  # per-item transaction, reported explicitly
                self.session.rollback()
                self.discard_unregistered_copy(item)
                entry = {
                    "path": str(group.source),
                    "status": "failed",
                    "detail": str(exc),
                    "evidence_id": None,
                    "evidence_ref": None,
                    "evidence_pk": None,
                    "selected_paths": selected,
                }
                audit(entry, result="failure")
                record(entry, "failed")
        return results

    def update_evidence_status(
        self, evidence_id: int, status: EvidenceStatus, *, actor: User | None = None
    ) -> Evidence | None:
        from app.auth.models import Case
        from app.auth.service import AuthService

        evidence = self.get_evidence_by_id(evidence_id)
        if evidence:
            case = self.session.get(Case, evidence.case_id)
            if case is None or case.archived_at is not None:
                raise PermissionError("Archived cases cannot change evidence status")
            auth = AuthService(self.session)
            persisted = self.session.get(User, actor.id) if actor is not None else None
            if persisted is None or not auth.user_can_write_case(persisted, evidence.case_id):
                raise PermissionError("An active case writer is required")
            evidence.status = status
            self.session.flush()
        return evidence

    # ------------------------------------------------------- files on disk
    # What the record actually points at, as opposed to what it claims: a case
    # store can be moved or cleaned by hand, and the investigator needs to see
    # that in the list rather than discover it during verification.
    STORED_PRESENT = "present"
    STORED_REFERENCE = "reference"
    STORED_MISSING = "missing"
    STORED_MODIFIED = "modified"  # from file_health(), not from the filesystem alone

    def stored_parts(self, evidence: Evidence) -> list[Path]:
        """Every file that belongs to this evidence, segments included."""
        target = evidence.stored_path or evidence.source_path
        if not target:
            return []
        path = Path(target)
        try:
            return self._split_image_parts(path)
        except FileNotFoundError:
            # A missing or incomplete segment set is reported by ``file_state``;
            # listing what the record names is still more useful than nothing.
            return [path]

    def file_state(self, evidence: Evidence) -> str:
        target = evidence.stored_path or evidence.source_path
        if not target:
            return self.STORED_MISSING
        # A split image is one item: checking only the canonical first segment
        # would report "present" while a later segment is gone. Resolve the
        # same complete set that hashing/export use and require every part.
        # An incomplete/gapped set is not truthfully present.
        try:
            parts = self._split_image_parts(Path(target))
        except (OSError, ValueError):
            return self.STORED_MISSING
        if not parts or not all(part.is_file() for part in parts):
            return self.STORED_MISSING
        return self.STORED_PRESENT if evidence.stored_path else self.STORED_REFERENCE

    def file_health(self, evidence: Evidence) -> dict[str, object]:
        """Non-mutating presence *and* hash check for one record.

        ``file_state`` alone sees only whether a path exists; a stored copy can
        be present but altered. This reports ``modified`` without changing the
        evidence status or writing custody/audit records - verification is
        still the explicit, recorded operation.
        """
        state = self.file_state(evidence)
        result: dict[str, object] = {
            "evidence_id": evidence.evidence_id,
            "state": state,
            "detail": "",
        }
        if state == self.STORED_MISSING:
            result["detail"] = "The file named by this record is not on disk"
            return result
        references = self._reference_hashes_of(evidence)
        if not references:
            result["detail"] = "No reference hash is available to compare"
            return result
        target = evidence.stored_path or evidence.source_path
        try:
            current = self._calculate_hashes(target, list(references))
        except (OSError, ValueError) as exc:
            result["state"] = self.STORED_MISSING
            result["detail"] = str(exc)
            return result
        mismatched = [
            algorithm.value for algorithm, value in references.items()
            if current[algorithm].lower() != value.lower()
        ]
        if mismatched:
            result["state"] = self.STORED_MODIFIED
            result["detail"] = "Hash mismatch: " + ", ".join(mismatched)
        else:
            result["detail"] = "Matches the reference hash"
        return result

    def disk_size(self, evidence: Evidence) -> int:
        """Bytes actually present on disk for this item."""
        return sum(
            part.stat().st_size for part in self.stored_parts(evidence) if part.is_file()
        )

    def check_files(self, case_id: int) -> dict[int, str]:
        """Cheap file state for every item, removed ones included."""
        return {
            evidence.id: self.file_state(evidence)
            for evidence in self.get_evidence_by_case(case_id, include_removed=True)
        }

    def check_file_health(self, case_id: int) -> dict[int, dict[str, object]]:
        """Presence *and* reference-hash health for every item in the case.

        Unlike ``check_files`` this reads the stored bytes, so it is used only
        by the explicit investigator "Check files" action, never on page load.
        """
        return {
            evidence.id: self.file_health(evidence)
            for evidence in self.get_evidence_by_case(case_id, include_removed=True)
        }

    def case_storage(self, case_id: int) -> dict[str, int]:
        """Counts and bytes for the storage summary in the page header."""
        items = self.get_evidence_by_case(case_id, include_removed=True)
        active = [item for item in items if not item.is_removed]
        return {
            "items": len(active),
            "bytes": sum(item.size_bytes for item in active),
            "missing": sum(
                1 for item in active if self.file_state(item) == self.STORED_MISSING
            ),
            "archived": sum(
                1 for item in active if item.status == EvidenceStatus.ARCHIVED
            ),
            "removed": sum(1 for item in items if item.is_removed),
        }

    # ------------------------------------------------------------- removal
    def remove_evidence(
        self, evidence_id: int, performed_by: User, reason: str = ""
    ) -> bool:
        """Take an item out of the case without deleting the record or files."""
        evidence = self.get_evidence_by_id(evidence_id)
        if not evidence or evidence.is_removed:
            return False
        from app.auth.service import AuthService
        auth_service = AuthService(self.session)
        if not auth_service.user_can_write_case(performed_by, evidence.case_id):
            raise PermissionError("Read-only users cannot remove evidence")

        evidence.removed_at = datetime.now(timezone.utc)
        evidence.removed_by_id = performed_by.id
        evidence.removal_reason = reason.strip() or None
        from app.findings.identity import invalidate_reviewed_sources
        invalidate_reviewed_sources(self.session, evidence_id=evidence.id, user=performed_by)
        self.session.add(CustodyEvent(
            evidence_id=evidence.id,
            event_type="removed",
            description=(
                "Evidence removed from the case record"
                + (f": {reason.strip()}" if reason.strip() else "")
            ),
            performed_by_id=performed_by.id,
            source_location=evidence.stored_path or evidence.source_path,
            tool_used="idfa_evidence_service",
        ))
        from app.audit.service import AuditService
        AuditService(self.session).log_event(
            event_type="evidence", action="remove", result="success",
            user=performed_by, case_id=evidence.case_id,
            target_type="evidence", target_id=evidence.id,
            details={"evidence_ref": evidence.evidence_id, "name": evidence.name,
                     "reason": reason.strip()},
        )
        self.session.flush()
        return True

    def return_evidence(self, evidence_id: int, performed_by: User) -> bool:
        """Undo a removal; the record and its files were never altered."""
        evidence = self.get_evidence_by_id(evidence_id)
        if not evidence or not evidence.is_removed:
            return False
        from app.auth.service import AuthService
        auth_service = AuthService(self.session)
        if not auth_service.user_can_write_case(performed_by, evidence.case_id):
            raise PermissionError("Read-only users cannot return evidence")

        evidence.removed_at = None
        evidence.removed_by_id = None
        evidence.removal_reason = None
        self.session.add(CustodyEvent(
            evidence_id=evidence.id,
            event_type="returned",
            description="Evidence returned to the case record",
            performed_by_id=performed_by.id,
            source_location=evidence.stored_path or evidence.source_path,
            tool_used="idfa_evidence_service",
        ))
        from app.audit.service import AuditService
        AuditService(self.session).log_event(
            event_type="evidence", action="return", result="success",
            user=performed_by, case_id=evidence.case_id,
            target_type="evidence", target_id=evidence.id,
            details={"evidence_ref": evidence.evidence_id, "name": evidence.name},
        )
        self.session.flush()
        return True

    def deletion_blockers(self, evidence: Evidence) -> list[str]:
        """Reasons a permanent deletion must wait, such as a running job."""
        from app.analysis.models import AnalysisJob, AnalysisJobStatus
        from app.examination.models import ExaminationJob, JobStatus

        running_exams = self.session.execute(
            select(ExaminationJob).where(
                ExaminationJob.evidence_id == evidence.id,
                ExaminationJob.status == JobStatus.RUNNING,
            )
        ).scalars().all()
        running_analysis = self.session.execute(
            select(AnalysisJob).where(
                AnalysisJob.evidence_id == evidence.id,
                AnalysisJob.status == AnalysisJobStatus.RUNNING,
            )
        ).scalars().all()
        blockers = []
        if running_exams:
            blockers.append(
                f"{len(running_exams)} examination job(s) are still running."
            )
        if running_analysis:
            blockers.append(
                f"{len(running_analysis)} background analysis job(s) are still running."
            )
        return blockers

    def deletion_impact(self, evidence: Evidence) -> dict[str, int]:
        """Counts of derived records that permanent evidence deletion removes."""
        from sqlalchemy import func

        from app.artifacts.models import Artifact
        from app.examination.models import ExaminationJob

        return {
            "jobs": int(self.session.execute(
                select(func.count()).select_from(ExaminationJob).where(
                    ExaminationJob.evidence_id == evidence.id
                )
            ).scalar_one()),
            "artifacts": int(self.session.execute(
                select(func.count()).select_from(Artifact).where(
                    Artifact.evidence_id == evidence.id
                )
            ).scalar_one()),
        }

    def case_store_files(self, evidence: Evidence) -> list[Path]:
        """Files this item owns inside its own case folder; never the source."""
        if not evidence.stored_path:
            return []
        configured = self.config.worker.evidence_root_windows or ""
        if not configured.strip():
            # Without a known case store there is no way to prove a file is
            # ours to delete, so nothing is deleted.
            return []
        root = Path(configured).resolve()
        # Case isolation: a stored_path pointing into a different case's folder
        # must never make another case's files deletable.
        case_root = (root / str(evidence.case_id)).resolve()
        owned: list[Path] = []
        for part in self.stored_parts(evidence):
            try:
                resolved = part.resolve()
                if part.is_file() and resolved.is_relative_to(case_root):
                    owned.append(part)
            except OSError:
                continue
        return owned

    def delete_evidence(
        self,
        evidence_id: int,
        performed_by: User,
        reason: str = "",
        *,
        delete_files: bool = True,
    ) -> dict[str, int]:
        """Delete evidence and all examination artifacts/results derived from it.

        Only files inside the case evidence folder are removed: the original
        acquisition path is never touched, and a tampered ``stored_path`` cannot
        be used to delete something outside the case.
        """
        evidence = self.get_evidence_by_id(evidence_id)
        if not evidence:
            raise ValueError("That evidence no longer exists.")
        from app.auth.service import AuthService
        auth_service = AuthService(self.session)
        if not auth_service.user_can_write_case(performed_by, evidence.case_id):
            raise PermissionError("Read-only users cannot delete evidence")

        blockers = self.deletion_blockers(evidence)
        if blockers:
            raise ValueError(" ".join(blockers))

        impact = self.deletion_impact(evidence)

        files = self.case_store_files(evidence) if delete_files else []
        freed = sum(part.stat().st_size for part in files)

        # Files first: if a file cannot be removed, the record stays so the
        # investigator can retry rather than lose track of a leftover copy. A
        # file that vanished since the dialog opened is already gone.
        for part in files:
            part.unlink(missing_ok=True)

        from sqlalchemy import delete
        from sqlalchemy.orm import load_only

        from app.analysis.models import AnalysisJob
        from app.artifacts.models import Artifact
        from app.artifacts.service import purge_artifact_rows
        from app.examination.models import ExaminationJob
        from app.audit.service import AuditService

        artifacts = self.session.execute(
            select(Artifact).options(load_only(
                Artifact.id, Artifact.case_id, Artifact.artifact_id, Artifact.vector_id,
            )).where(Artifact.evidence_id == evidence.id)
        ).scalars().all()
        purge_artifact_rows(self.session, artifacts)
        self.session.execute(delete(AnalysisJob).where(
            AnalysisJob.evidence_id == evidence.id
        ))
        self.session.execute(delete(ExaminationJob).where(
            ExaminationJob.evidence_id == evidence.id
        ))
        self.session.expire(evidence, ["examinations"])

        AuditService(self.session).log_event(
            event_type="evidence", action="delete", result="success",
            user=performed_by, case_id=evidence.case_id,
            target_type="evidence", target_id=evidence.id,
            details={
                "evidence_ref": evidence.evidence_id,
                "name": evidence.name,
                "reason": reason.strip(),
                "files_deleted": len(files),
                "bytes_freed": freed,
                "source_kept": evidence.source_path,
                "examination_jobs_deleted": impact["jobs"],
                "artifacts_deleted": impact["artifacts"],
            },
        )

        self.session.delete(evidence)
        self.session.flush()
        return {
            "files": len(files),
            "bytes": freed,
            "jobs": impact["jobs"],
            "artifacts": impact["artifacts"],
        }

    # ------------------------------------------------------------- metadata
    def update_details(
        self, evidence_id: int, name: str, description: str, performed_by: User
    ) -> bool:
        evidence = self.get_evidence_by_id(evidence_id)
        if not evidence:
            return False
        from app.auth.service import AuthService
        auth_service = AuthService(self.session)
        if not auth_service.user_can_write_case(performed_by, evidence.case_id):
            raise PermissionError("Read-only users cannot update evidence details")
        name = name.strip()
        if not name:
            raise ValueError("The evidence name cannot be empty.")

        evidence.name = name
        evidence.description = description.strip() or None
        self.session.add(CustodyEvent(
            evidence_id=evidence.id,
            event_type="details_edited",
            description=f"Evidence details edited (name: {name})",
            performed_by_id=performed_by.id,
            tool_used="idfa_evidence_service",
        ))
        from app.audit.service import AuditService
        AuditService(self.session).log_event(
            event_type="evidence", action="edit", result="success",
            user=performed_by, case_id=evidence.case_id,
            target_type="evidence", target_id=evidence.id,
            details={"evidence_ref": evidence.evidence_id, "name": name},
        )
        self.session.flush()
        return True

    # ---------------------------------------------------------- reference hash
    _HEX_LENGTH = {
        HashAlgorithm.SHA256: 64,
        HashAlgorithm.MD5: 32,
        HashAlgorithm.SHA1: 40,
    }

    def set_reference_hash(
        self,
        evidence_id: int,
        algorithm: HashAlgorithm,
        hash_value: str,
        performed_by: User,
        note: str = "",
        progress_callback=None,
    ) -> dict[HashAlgorithm, bool]:
        """Adopt a hash from the evidence bag, then verify the file against it.

        The supplied value becomes the reference and the stored copy is hashed
        immediately, so a mismatch is visible at once rather than at the next
        verification run.
        """
        evidence = self.get_evidence_by_id(evidence_id)
        if not evidence:
            raise ValueError("That evidence no longer exists.")
        from app.auth.service import AuthService
        auth_service = AuthService(self.session)
        if not auth_service.user_can_write_case(performed_by, evidence.case_id):
            raise PermissionError("Read-only users cannot set reference hash")

        value = hash_value.strip().lower()
        expected = self._HEX_LENGTH[algorithm]
        if not re.fullmatch(rf"[0-9a-f]{{{expected}}}", value):
            raise ValueError(
                f"A {algorithm.value.upper()} hash is {expected} hexadecimal characters."
            )

        record = next(
            (
                item
                for item in evidence.hashes
                if item.algorithm == algorithm and item.is_reference
            ),
            None,
        )
        if record is None:
            record = EvidenceHash(
                evidence_id=evidence.id,
                algorithm=algorithm,
                hash_value=value,
                is_reference=True,
                calculated_by_id=performed_by.id,
            )
            self.session.add(record)
        else:
            record.hash_value = value

        self.session.add(CustodyEvent(
            evidence_id=evidence.id,
            event_type="hash_reference_set",
            description=(
                f"{algorithm.value.upper()} reference hash recorded from an external source"
                + (f" ({note.strip()})" if note.strip() else "")
            ),
            performed_by_id=performed_by.id,
            tool_used="idfa_evidence_service",
            metadata_json=json.dumps({"algorithm": algorithm.value, "value": value}),
        ))
        from app.audit.service import AuditService
        AuditService(self.session).log_event(
            event_type="evidence", action="set_reference_hash", result="success",
            user=performed_by, case_id=evidence.case_id,
            target_type="evidence", target_id=evidence.id,
            details={"evidence_ref": evidence.evidence_id,
                     "algorithm": algorithm.value, "hash": value},
        )
        self.session.flush()

        return self.verify_integrity(evidence_id, performed_by, progress_callback)

    # -------------------------------------------------------------- export
    def export_copy(
        self,
        evidence_id: int,
        destination: str | Path,
        performed_by: User,
        progress_callback=None,
    ) -> dict[str, object]:
        """Copy the evidence out, then hash the copy to prove it arrived intact."""
        evidence = self.get_evidence_by_id(evidence_id)
        if not evidence:
            raise ValueError("That evidence no longer exists.")

        parts = [part for part in self.stored_parts(evidence) if part.is_file()]
        if not parts:
            raise FileNotFoundError(
                "None of this item's files are present on disk, so there is "
                "nothing to export."
            )

        target_dir = Path(destination)

        # Check every segment before copying any of them.  This also rejects
        # exporting into the source directory, including hard links and symlinks.
        targets = [target_dir / part.name for part in parts]
        target_names: set[str] = set()
        for target in targets:
            name = os.path.normcase(os.path.abspath(target))
            if name in target_names or os.path.lexists(target):
                raise FileExistsError(f"Export destination already exists: {target}")
            target_names.add(name)

        # Case isolation: export writes custody and audit records, so it is a
        # write operation. Require a persisted active writer on the open case
        # before creating the destination or writing any file/DB row (the same
        # check verify_integrity uses). Path validation above stays first so an
        # unsafe destination is rejected regardless of the actor.
        from app.auth.service import AuthService

        persisted = self.session.get(User, getattr(performed_by, "id", None))
        if persisted is None or not AuthService(self.session).user_can_write_case(
            persisted, evidence.case_id
        ):
            raise PermissionError("An active case writer is required to export evidence")

        target_dir.mkdir(parents=True, exist_ok=True)
        total = sum(part.stat().st_size for part in parts)
        copied_bytes = 0
        copied: list[Path] = []
        chunk_size = self.config.forensics.chunk_size_bytes
        for part, target in zip(parts, targets):
            with open(part, "rb") as source_file, open(target, "xb") as target_file:
                while chunk := source_file.read(chunk_size):
                    target_file.write(chunk)
                    copied_bytes += len(chunk)
                    if progress_callback:
                        progress_callback(
                            f"Copying {part.name}", copied_bytes, total
                        )
            shutil.copystat(part, target)
            copied.append(target)

        references = {
            item.algorithm: item.hash_value
            for item in evidence.hashes
            if item.is_reference
        }
        verified: bool | None = None
        if references:
            if progress_callback:
                progress_callback("Hashing the exported copy", 0, 1)
            current = self._calculate_hashes(str(copied[0]), list(references))
            verified = all(
                current[algo].lower() == value.lower()
                for algo, value in references.items()
            )

        self.session.add(CustodyEvent(
            evidence_id=evidence.id,
            event_type="exported",
            description=(
                f"Exported {len(copied)} file(s) to {target_dir}"
                + ("; hash verified" if verified else
                   "; hash mismatch" if verified is False else "")
            ),
            performed_by_id=performed_by.id,
            source_location=evidence.stored_path or evidence.source_path,
            destination_location=str(target_dir),
            tool_used="idfa_evidence_service",
        ))
        from app.audit.service import AuditService
        AuditService(self.session).log_event(
            event_type="evidence", action="export", result="success",
            user=performed_by, case_id=evidence.case_id,
            target_type="evidence", target_id=evidence.id,
            details={"evidence_ref": evidence.evidence_id,
                     "destination": str(target_dir), "verified": verified},
        )
        self.session.flush()
        return {
            "files": [str(path) for path in copied],
            "destination": str(target_dir),
            "verified": verified,
        }

    def case_manifest(self, case_id: int) -> list[dict[str, object]]:
        """One row per evidence item, for a CSV/JSON case manifest."""
        from app.auth.models import Case

        case = self.session.get(Case, case_id)
        rows: list[dict[str, object]] = []
        for evidence in self.get_evidence_by_case(case_id, include_removed=True):
            references = {
                item.algorithm.value: item.hash_value
                for item in evidence.hashes
                if item.is_reference
            }
            verified = [item for item in evidence.hashes if item.verified_at]
            rows.append({
                "case": case.case_id if case else case_id,
                "evidence_id": evidence.evidence_id,
                "name": evidence.name,
                "type": evidence.evidence_type.value,
                "status": evidence.status.value,
                "removed": evidence.is_removed,
                "removal_reason": evidence.removal_reason or "",
                "source_path": evidence.source_path,
                "stored_path": evidence.stored_path or "",
                "file_state": self.file_state(evidence),
                "size_bytes": evidence.size_bytes,
                "hashes": references,
                "last_verified": (
                    max(item.verified_at for item in verified).isoformat()
                    if verified else ""
                ),
                "registered_at": (
                    evidence.registered_at.isoformat()
                    if evidence.registered_at else ""
                ),
                "custody_events": len(evidence.custody_events),
            })
        return rows

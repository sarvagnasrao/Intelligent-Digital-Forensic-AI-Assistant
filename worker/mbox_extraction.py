"""Extract searchable message text from an mbox evidence file.

The output belongs to the archive artifact, not to individually registered
messages. Envelope separators and MIME decoding are parser interpretations;
the archive's original bytes and digest remain the authoritative evidence.
"""

import mailbox
import os
import tempfile

try:
    from .email_extraction import extract_email_text
except ImportError:  # Direct execution as python worker/main.py
    from email_extraction import extract_email_text


def extract_mbox_text(content: bytes, warnings: list[str] | None = None) -> str | None:
    """Read standard mbox messages without modifying the evidence or attachments.

    Uses a temporary copy because stdlib mailbox requires a filesystem path.
    Non-mbox, empty and unsupported mailbox variants can yield no text. Each
    message is labelled with its mailbox key so derived text can be traced
    back to an envelope record; attachment provenance comes from the delegated
    :func:`extract_email_text` call. No OCR is performed.
    """
    if not content.startswith(b"From "):
        return None
    path = None
    box = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mbox") as temp:
            path = temp.name
            temp.write(content)
        box = mailbox.mbox(path, create=False)
        parts = []
        count = 0
        for key in box.iterkeys():
            count += 1
            # Re-serializing mailbox's Message converts raw 8-bit body bytes
            # before the MIME charset is applied, corrupting legacy mail.
            text = extract_email_text(box.get_bytes(key), warnings=warnings)
            if text.strip():
                parts.append(f"[mbox message {count} | key={key}]\n{text}")
        return "\n\n".join(parts) or None
    except (OSError, ValueError, mailbox.Error) as exc:
        if warnings is not None:
            warnings.append(f"mbox parse failed: {exc}")
        return None
    finally:
        if box is not None:
            box.close()
        if path is not None:
            try:
                os.unlink(path)
            except OSError:
                pass

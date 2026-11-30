"""Extract searchable text and attachment provenance from RFC 822 messages.

Headers and text bodies are decoded with the stdlib email parser.  Attached
files are never executed; a bounded subset (text parts, PDFs and, within a
depth limit, nested messages) may have derived text extracted, and every such
extraction is labelled separately from the attachment metadata so a caller
can tell metadata-only entries from actual content.  No OCR is performed.
"""

import hashlib
import re
from email import policy
from email.parser import BytesParser
from html import unescape

PARSER_VERSION = "1.0.0"
MAX_ATTACHMENT_CHARS = 20000
MAX_NESTED_DEPTH = 2


def _simple_html_text(text: str) -> str | None:
    """Recognize only attribute-free markup, without discarding source-bearing HTML."""
    if re.search(r"<(?!/?[a-zA-Z][a-zA-Z0-9]*\s*/?>)", text):
        return None
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", text)).split())


def _append_attachment_text(
    store: list[str],
    index: int,
    filename: str,
    extractor: str,
    text: str,
    limit: int,
) -> bool:
    """Store bounded derived attachment content under an explicit provenance label."""
    if limit <= 0 or not text or not text.strip():
        return False
    text = text.strip()
    truncated = False
    if limit > 0 and len(text) > limit:
        text = text[:limit]
        truncated = True
    header = f"[Attachment {index} content: {filename} | extractor={extractor}]"
    store.append(header + "\n" + text + ("\n[attachment content truncated]" if truncated else ""))
    return True


def extract_email_text(
    content: bytes,
    warnings: list[str] | None = None,
    max_attachment_chars: int = 0,
    nested_depth: int = MAX_NESTED_DEPTH,
) -> str:
    """Decode message headers and text bodies; record attachment provenance.

    Distinct alternatives retain their original source text and MIME
    provenance. Attachment metadata (part index, filename, type, disposition,
    Content-ID, charset, byte count, SHA-256) is always emitted. Attachment
    content is metadata-only by default: callers must explicitly opt in with a
    positive ``max_attachment_chars`` before any derived attachment text is
    included, so unstructured search never treats attachment bytes as body text.
    """
    message = BytesParser(policy=policy.default).parsebytes(content)
    part_index = {id(part): number for number, part in enumerate(message.walk(), 1)}
    parts = [f"{name}: {value}" for name, value in message.items()]

    def visit(part):
        disposition = part.get_content_disposition()
        if disposition == "attachment" or (disposition != "inline" and part.get_filename()):
            return []
        if part.is_multipart():
            children = list(part.iter_parts())
            if part.get_content_type() == "message/rfc822":
                result = []
                for child in children:
                    result.extend(f"{name}: {value}" for name, value in child.items())
                    result.extend(visit(child))
                return result
            if part.get_content_subtype() == "alternative":
                result = []
                seen = set()
                plain_texts = set()
                for index, child in enumerate(children, 1):
                    child_text = visit(child)
                    if not child_text:
                        continue
                    kind = child.get_content_type()
                    for text in child_text:
                        if text in seen:
                            continue
                        if kind == "text/html" and _simple_html_text(text) in plain_texts:
                            continue
                        seen.add(text)
                        if kind == "text/plain":
                            plain_texts.add(" ".join(text.split()))
                        result.append(f"[Alternative {index}: {kind}]\n{text}")
                return result
            result = []
            for child in children:
                result.extend(visit(child))
            return result
        # Calendar invitations commonly carry attendee addresses and locations
        # in an inline text/calendar part, sometimes without a plain-text body.
        # Keep the decoded iCalendar source rather than inferring identities.
        if part.get_content_type() in ("text/plain", "text/html", "text/calendar"):
            payload = part.get_payload(decode=True)
            charset = part.get_content_charset() or "ascii"
            if isinstance(payload, bytes):
                try:
                    payload.decode(charset, errors="strict")
                except (LookupError, UnicodeError):
                    if warnings is not None:
                        warnings.append(
                            f"email {part.get_content_type()} body has invalid or "
                            f"unknown charset {charset}"
                        )
            try:
                text = part.get_content()
            except (LookupError, UnicodeError):
                text = (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
            if isinstance(text, str) and text.strip():
                text = text.strip()
                if part.get_content_type() == "text/html":
                    decoded = unescape(text)
                    if decoded != text:
                        return [f"{text}\n[HTML character references decoded]\n{decoded}"]
                return [text]
        return []

    parts.extend(visit(message))

    try:
        attachments = list(message.iter_attachments()) if message.is_multipart() else []
    except Exception as exc:
        attachments = []
        if warnings is not None:
            warnings.append(f"attachment walk failed: {exc}")

    attachment_metadata: list[str] = []
    attachment_texts: list[str] = []
    for attachment in attachments:
        index = part_index.get(id(attachment), 0)
        filename = attachment.get_filename() or "(unnamed)"
        content_type = attachment.get_content_type()
        try:
            payload = attachment.get_payload(decode=True)
        except Exception as exc:
            payload = None
            if warnings is not None:
                warnings.append(f"attachment {index} ({filename}) decode failed: {exc}")
        has_bytes = isinstance(payload, (bytes, bytearray))
        size = len(payload) if has_bytes else 0
        digest = hashlib.sha256(bytes(payload)).hexdigest() if has_bytes else "(unavailable)"
        metadata = [
            f"[Attachment {index}] {filename}",
            f"  type={content_type}",
            f"  disposition={attachment.get_content_disposition() or '(none)'}",
            f"  content-id={attachment.get('Content-ID') or '(none)'}",
            f"  charset={attachment.get_content_charset() or '(none)'}",
            f"  size={size} bytes",
            f"  sha256={digest}",
            f"  parser=stdlib-email v{PARSER_VERSION}",
        ]

        extracted = False
        if has_bytes and content_type.startswith("text/"):
            charset = attachment.get_content_charset() or "utf-8"
            try:
                bytes(payload).decode(charset, errors="strict")
            except (LookupError, UnicodeError) as exc:
                if warnings is not None:
                    warnings.append(f"attachment {index} charset {charset} invalid: {exc}")
            text = bytes(payload).decode(charset, errors="replace")
            extracted = _append_attachment_text(
                attachment_texts, index, filename, f"text ({charset})", text, max_attachment_chars
            )
        elif has_bytes and content_type == "application/pdf":
            try:
                from .document_extraction import extract_pdf_text
            except ImportError:
                from document_extraction import extract_pdf_text
            try:
                text = extract_pdf_text(
                    bytes(payload), max_chars=max_attachment_chars or None, warnings=warnings
                )
            except Exception as exc:
                text = None
                if warnings is not None:
                    warnings.append(f"attachment {index} PDF extraction failed: {exc}")
            extracted = _append_attachment_text(
                attachment_texts, index, filename, "QtPdf", text or "", max_attachment_chars
            )
        elif content_type == "message/rfc822" and nested_depth > 0:
            try:
                nested = attachment.as_bytes()
                text = extract_email_text(
                    nested, warnings, max_attachment_chars=max_attachment_chars,
                    nested_depth=nested_depth - 1,
                )
            except Exception as exc:
                text = None
                if warnings is not None:
                    warnings.append(f"attachment {index} nested message failed: {exc}")
            extracted = _append_attachment_text(
                attachment_texts, index, filename, "nested RFC822", text or "", max_attachment_chars
            )

        metadata.append(f"  content={'extracted' if extracted else 'metadata only'}")
        attachment_metadata.append("\n".join(metadata))

    if attachment_metadata:
        parts.append("[Attachments]")
        parts.extend(attachment_metadata)
    if attachment_texts:
        parts.extend(attachment_texts)
    return "\n".join(parts)

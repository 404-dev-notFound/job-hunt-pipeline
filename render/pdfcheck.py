"""Output-PDF screen: refuse compiled PDFs that carry active content (they are sent to employers).

Standard library only. Looks at the PDF's object dictionaries (raw, and inside decompressed /ObjStm streams) for
JavaScript, launch/submit/import actions, auto-run actions, embedded files and rich media, and at every /URI target.
Page content streams are not scanned, so a CV that merely prints the text "/JS" is fine. A file this cannot parse
safely (decompression over the cap) is refused.
"""
from __future__ import annotations

import re
import zlib

MAX_DECOMPRESSED = 40 * 1024 * 1024
FORBIDDEN_KEYS = (
    "JavaScript", "JS", "Launch", "AA", "EmbeddedFile", "EmbeddedFiles", "RichMedia", "SubmitForm",
    "ImportData", "GoToR", "GoToE", "Rendition", "Movie", "Sound", "XFA", "AcroForm", "FileAttachment",
)
_KEY = re.compile(rb"/(" + b"|".join(k.encode() for k in FORBIDDEN_KEYS) + rb")(?![A-Za-z0-9#])")
_URI = re.compile(rb"/URI\s*(\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]*>)")
_OPEN_ACTION = re.compile(rb"/OpenAction\s*(\[|<<|(\d+)\s+(\d+)\s+R)")
_STREAM = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
ALLOWED_SCHEMES = ("http://", "https://", "mailto:")


def _unescape(raw: bytes) -> bytes:
    if raw.startswith(b"<"):
        digits = re.sub(rb"\s", b"", raw[1:-1])
        digits += b"0" * (len(digits) % 2)
        try:
            return bytes.fromhex(digits.decode("ascii"))
        except ValueError:
            return b""
    return re.sub(rb"\\(.)", rb"\1", raw[1:-1])


def _objstm_as_objects(head: bytes, inflated: bytes) -> bytes:
    """Rewrite a decompressed object stream as `N 0 obj <body> endobj` text so compressed objects can be looked up like plain ones."""
    count, first = re.search(rb"/N\s+(\d+)", head), re.search(rb"/First\s+(\d+)", head)
    if not count or not first:
        return inflated
    n, offset = int(count.group(1)), int(first.group(1))
    pairs = re.findall(rb"(\d+)\s+(\d+)", inflated[:offset])[:n]
    bodies = []
    for index, (num, rel) in enumerate(pairs):
        start = offset + int(rel)
        end = offset + int(pairs[index + 1][1]) if index + 1 < len(pairs) else len(inflated)
        bodies.append(num + b" 0 obj\n" + inflated[start:end].strip() + b"\nendobj\n")
    return b"".join(bodies) or inflated


def _dictionaries(data: bytes) -> tuple[list[bytes], bool]:
    """Raw non-stream bytes plus every decompressed object stream; second value False when a cap was exceeded."""
    parts: list[bytes] = []
    budget = MAX_DECOMPRESSED
    cursor = 0
    for match in _STREAM.finditer(data):
        head = data[cursor:match.start()]
        parts.append(head)
        cursor = match.end()
        if b"/ObjStm" not in head[-400:]:
            continue
        try:
            decoder = zlib.decompressobj()
            inflated = decoder.decompress(match.group(1), budget + 1)
        except zlib.error:
            continue
        budget -= len(inflated)
        if budget < 0:
            return parts, False
        parts.append(_objstm_as_objects(head, inflated))
    parts.append(data[cursor:])
    return parts, True


def _open_action_is_destination(joined: bytes, match: re.Match[bytes]) -> bool:
    """hyperref writes `/OpenAction N 0 R` pointing at a destination array or an internal /GoTo: a view, not an action."""
    if match.group(1) == b"[":
        return True
    if match.group(2) is None:
        return False
    target = re.search(rb"(?<!\d)" + match.group(2) + rb"\s+" + match.group(3) + rb"\s+obj\s*(.{0,200})", joined, re.S)
    if target is None:
        return False
    body = target.group(1)
    return body.startswith(b"[") or re.match(rb"<<\s*/S\s*/GoTo\s+/D\s*\[[^\]]*\]\s*>>", body) is not None


def _decoded_streams(data: bytes, budget: int = MAX_DECOMPRESSED):
    """Yield the raw PDF and every Flate stream decoded, within a total byte budget."""
    yield data
    for match in _STREAM.finditer(data):
        try:
            inflated = zlib.decompressobj().decompress(match.group(1), budget + 1)
        except zlib.error:
            continue
        budget -= len(inflated)
        if budget < 0:
            return
        yield inflated


def contains_foreign_bytes(data: bytes, sentinels) -> bool:
    return any(s in blob for blob in _decoded_streams(data) for s in sentinels if s)


def scan_pdf(data: bytes, sentinels=()) -> list[str]:
    """Problems found in the PDF (empty = acceptable)."""
    if not data.startswith(b"%PDF-"):
        return ["not a PDF"]
    parts, complete = _dictionaries(data)
    problems = [] if complete else ["object streams are too large to inspect"]
    joined = b"\n".join(parts)
    problems.extend("active content: /OpenAction" for m in _OPEN_ACTION.finditer(joined) if not _open_action_is_destination(joined, m))
    for part in parts:
        for key in sorted({m.group(1).decode() for m in _KEY.finditer(part)}):
            problems.append(f"active content: /{key}")
        for m in _URI.finditer(part):
            target = _unescape(m.group(1)).decode("latin-1").strip().lower()
            if not target.startswith(ALLOWED_SCHEMES):
                problems.append("link target is not http, https or mailto")
    if sentinels and contains_foreign_bytes(data, sentinels):
        problems.append("the PDF contains bytes of a file that is not part of this request")
    return sorted(set(problems))

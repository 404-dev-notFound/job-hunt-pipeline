"""Output-PDF screen: refuse compiled PDFs that carry active content or foreign bytes (they are sent to employers).

Standard library only. Fails closed: anything it cannot read, decode or finish inside its limits is a problem.

What it does
- indexes every indirect object (`N G obj ... endobj`), including the objects packed inside /ObjStm streams;
- decodes #xx escapes in names BEFORE matching (`/J#61vaScript` is `/JavaScript`);
- refuses JavaScript, launch/submit/import/remote-goto actions, auto-run actions, embedded files, rich media and
  forms; `/OpenAction` is allowed only when it points at a destination array or an internal /GoTo;
- refuses every /URI that is not a literal http, https or mailto string (an indirect `/URI 9 0 R` is refused);
- refuses object streams with any filter but a single FlateDecode, and any stream that does not inflate;
- optionally refuses PDFs whose decoded streams contain the given sentinel bytes (files of other requests);
- stops with a problem after MAX_BYTES, MAX_OBJECTS or TIME_LIMIT_S.
Page content streams are not scanned for names, so a CV that prints the text "/JS" is fine.
"""
from __future__ import annotations

import re
import time
import zlib

MAX_DECOMPRESSED = 40 * 1024 * 1024
MAX_BYTES = 20 * 1024 * 1024
MAX_OBJECTS = 200_000
MAX_PROBLEMS = 50
TIME_LIMIT_S = 5.0
FORBIDDEN_KEYS = (
    "JavaScript", "JS", "Launch", "AA", "EmbeddedFile", "EmbeddedFiles", "RichMedia", "SubmitForm",
    "ImportData", "GoToR", "GoToE", "Rendition", "Movie", "Sound", "XFA", "AcroForm", "FileAttachment", "Filespec",
)
ALLOWED_SCHEMES = ("http://", "https://", "mailto:")
LIMIT_PROBLEM = "inspection limit exceeded (size, objects or time)"

_KEY = re.compile(rb"/(" + b"|".join(k.encode() for k in FORBIDDEN_KEYS) + rb")(?![A-Za-z0-9])")
_URI = re.compile(rb"/URI\s*(\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]*>|\d+\s+\d+\s+R)", re.S)
_OPEN_ACTION = re.compile(rb"/OpenAction\s*(\[|<<|(\d+)\s+(\d+)\s+R)")
_OBJ = re.compile(rb"(?<![0-9])(\d{1,8})\s+(\d{1,5})\s+obj\b")
_STREAM_START = re.compile(rb">>\s*stream\r?\n")
_FILTER = re.compile(rb"/Filter\s*(\[[^\]]*\]|/[A-Za-z0-9]+)")
_STREAM = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
_NAME_ESCAPE = re.compile(rb"#([0-9A-Fa-f]{2})")


class _Limit(Exception):
    pass


def normalize_names(raw: bytes) -> bytes:
    """Decode #xx escapes (applied to the whole dictionary text: over-normalising only ever finds more, never less)."""
    return _NAME_ESCAPE.sub(lambda m: bytes([int(m.group(1), 16)]), raw)


def _string_value(raw: bytes) -> bytes:
    if raw.startswith(b"<"):
        digits = re.sub(rb"\s", b"", raw[1:-1])
        digits += b"0" * (len(digits) % 2)
        try:
            value = bytes.fromhex(digits.decode("ascii"))
        except ValueError:
            return b""
    else:
        def esc(m: re.Match[bytes]) -> bytes:
            c = m.group(1)
            if c[:1].isdigit():
                return bytes([int(c, 8) & 0xFF])
            return {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"\n": b"", b"\r": b""}.get(c, c)
        value = re.sub(rb"\\([0-7]{1,3}|.|\n)", esc, raw[1:-1], flags=re.S)
    if value.startswith(b"\xfe\xff"):
        return value[2:].decode("utf-16-be", "ignore").encode("utf-8", "ignore")
    return value


def _objstm_objects(head: bytes, inflated: bytes) -> list[tuple[int, bytes]]:
    count, first = re.search(rb"/N\s+(\d+)", head), re.search(rb"/First\s+(\d+)", head)
    if not count or not first:
        raise ValueError("object stream without /N and /First")
    n, offset = int(count.group(1)), int(first.group(1))
    pairs = re.findall(rb"(\d+)\s+(\d+)", inflated[:offset])[:n]
    if not pairs:
        raise ValueError("object stream without an object table")
    out = []
    for index, (num, rel) in enumerate(pairs):
        start = offset + int(rel)
        end = offset + int(pairs[index + 1][1]) if index + 1 < len(pairs) else len(inflated)
        out.append((int(num), inflated[start:end].strip()))
    return out


class _Scan:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.deadline = time.monotonic() + TIME_LIMIT_S
        self.budget = MAX_DECOMPRESSED
        self.problems: set[str] = set()
        self.index: dict[int, bytes] = {}
        self.dicts: list[bytes] = []
        self.objects = 0

    def tick(self) -> None:
        self.objects += 1
        if self.objects > MAX_OBJECTS or (self.objects % 256 == 0 and time.monotonic() > self.deadline):
            raise _Limit

    def add_object(self, num: int, body: bytes) -> None:
        norm = normalize_names(body)
        self.index.setdefault(num, norm[:300].lstrip())
        self.dicts.append(norm)

    def read_objects(self) -> None:
        data = self.data
        previous_end = 0
        for match in _OBJ.finditer(data):
            self.tick()
            if match.start() < previous_end:
                continue
            end = data.find(b"endobj", match.end())
            end = len(data) if end == -1 else end
            body = data[match.end():end]
            previous_end = end
            split = _STREAM_START.search(body)
            head = body if split is None else body[:split.start() + 2]
            self.add_object(int(match.group(1)), head)
            if b"/ObjStm" in normalize_names(head):
                self.read_objstm(normalize_names(head), b"" if split is None else body[split.end():])
        # Everything outside the indexed objects counts too (trailers, incremental updates, objects the index missed):
        # the whole file with stream bodies cut out is scanned as one more dictionary text.
        self.dicts.append(normalize_names(_STREAM.sub(b"stream\nendstream", data)))

    def read_objstm(self, head: bytes, raw: bytes) -> None:
        filters = [f.replace(b" ", b"") for f in _FILTER.findall(head)]
        if (filters and filters not in ([b"/FlateDecode"], [b"[/FlateDecode]"])) or b"/DecodeParms" in head:
            self.problems.add("an object stream uses a filter this check cannot read")
            return
        stream = raw[:raw.rfind(b"endstream")] if b"endstream" in raw else raw
        try:
            inflated = zlib.decompressobj().decompress(stream.rstrip(b"\r\n"), self.budget + 1) if filters else stream
            self.budget -= len(inflated)
            if self.budget < 0:
                raise _Limit
            self.dicts.append(normalize_names(inflated))  # always scan the raw text too, whatever the header says
            objects = _objstm_objects(head, inflated)
        except zlib.error:
            self.problems.add("an object stream could not be decompressed")
            return
        except ValueError:
            self.problems.add("an object stream could not be parsed")
            return
        for num, body in objects:
            self.tick()
            self.add_object(num, body)

    def open_action_is_view(self, match: re.Match[bytes]) -> bool:
        if match.group(1) == b"[":
            return True
        if match.group(2) is None:
            return False
        body = self.index.get(int(match.group(2)), b"")
        return body.startswith(b"[") or re.match(rb"<<\s*/S\s*/GoTo\s+/D\s*\[[^\]]*\]\s*>>", body) is not None

    def check_dictionaries(self) -> None:
        for text in self.dicts:
            if len(self.problems) >= MAX_PROBLEMS:
                raise _Limit
            for key in sorted({m.group(1).decode() for m in _KEY.finditer(text)}):
                self.problems.add(f"active content: /{key}")
            for m in _OPEN_ACTION.finditer(text):
                self.tick()
                if not self.open_action_is_view(m):
                    self.problems.add("active content: /OpenAction")
            for m in _URI.finditer(text):
                value = m.group(1)
                if value[:1] not in (b"(", b"<"):
                    self.problems.add("a link target is an indirect reference this check cannot read")
                elif not _string_value(value).decode("latin-1").strip().lower().startswith(ALLOWED_SCHEMES):
                    self.problems.add("link target is not http, https or mailto")


def _decoded_streams(data: bytes, deadline: float):
    """Yield the raw PDF and every Flate stream decoded, within a byte budget and a deadline."""
    budget = MAX_DECOMPRESSED
    yield data
    for count, match in enumerate(_STREAM.finditer(data)):
        if count % 256 == 0 and time.monotonic() > deadline:
            raise _Limit
        try:
            inflated = zlib.decompressobj().decompress(match.group(1), budget + 1)
        except zlib.error:
            continue
        budget -= len(inflated)
        if budget < 0:
            raise _Limit
        yield inflated


def contains_foreign_bytes(data: bytes, sentinels, deadline: float | None = None) -> bool:
    deadline = deadline if deadline is not None else time.monotonic() + TIME_LIMIT_S
    return any(s in blob for blob in _decoded_streams(data, deadline) for s in sentinels if s)


def scan_pdf(data: bytes, sentinels=()) -> list[str]:
    """Problems found in the PDF (empty = acceptable)."""
    if not data.startswith(b"%PDF-"):
        return ["not a PDF"]
    if len(data) > MAX_BYTES:
        return [LIMIT_PROBLEM]
    scan = _Scan(data)
    try:
        scan.read_objects()
        scan.check_dictionaries()
        if sentinels and contains_foreign_bytes(data, sentinels, scan.deadline):
            scan.problems.add("the PDF contains bytes of a file that is not part of this request")
    except _Limit:
        scan.problems.add(LIMIT_PROBLEM)
    return sorted(scan.problems)

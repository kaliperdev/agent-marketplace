"""Any readable Drive file's text: the one entry point read_drive_file uses.

How depends on the kind (kinds.py): Google's own files converted by Drive to
their Office format, uploaded files downloaded as they are. Both become text in
document_text, so a sheet keeps its rows and a PDF its words.
"""

from __future__ import annotations

import io
import json
import os
import urllib.request
import zipfile
from dataclasses import asdict, dataclass, replace

from agent_kit.cache import DiskCache
from gdrive_agent.document_text import Extracted, UnreadableDocument, extract
from gdrive_agent.drive import DriveIndex, DriveItem
from gdrive_agent.kinds import Kind, kind_of

MAX_CHARS = 200_000
MAX_BYTES = 25 * 1024 * 1024
# Office files are zips, and the reader parses each part whole, so what matters
# is the unpacked size, not the file's.
# Measured 2026-10-14: reading a workbook peaks at about 19x its unpacked size
# (10 MB -> 241 MB, 25 MB -> 537 MB), so 16 MB fits the catalog's 512 MB with the
# agent's own ~75 MB (tests/test_files.py ties the two together).
MAX_UNZIPPED_BYTES = 16 * 1024 * 1024


class Unreadable(RuntimeError):
    """The file exists and cannot be turned into text; the message says why."""


@dataclass(frozen=True)
class FileText:
    name: str
    link: str
    kind: str
    text: str
    truncated: bool
    """The first sheet as a table, for a spreadsheet; None for prose.

    `more_tables` is the rows' own flag, not `truncated`: cutting the text at a
    character limit drops no row, and a second sheet is never in the rows.
    """
    columns: list[str] | None = None
    rows: list[list[str]] | None = None
    more_tables: bool = False


class FileReader:
    def __init__(self, index: DriveIndex, cache: DiskCache,
                 max_chars: int = MAX_CHARS, max_bytes: int = MAX_BYTES,
                 max_unzipped: int = MAX_UNZIPPED_BYTES) -> None:
        self.index, self.cache = index, cache
        self.max_chars, self.max_bytes, self.max_unzipped = max_chars, max_bytes, max_unzipped

    def read(self, file_id: str) -> FileText:
        item = self.index.file(file_id)
        kind = kind_of(item.mime_type)
        if not kind.readable:
            raise Unreadable(f"{item.name} ({kind.label}): {kind.why_not}")
        got = self._extracted(item, kind)
        return FileText(
            name=item.name, link=item.link, kind=kind.label,
            text=got.text[: self.max_chars], truncated=got.unread_pages or len(got.text) > self.max_chars,
            columns=got.columns, rows=got.rows, more_tables=got.more_tables,
        )

    def _extracted(self, item: DriveItem, kind: Kind) -> Extracted:
        # Keyed by revision: DiskCache never expires, so an edited file must miss.
        key = f"gdrive-ocr-v1:{item.id}#{item.modified}"
        # Before the cache: an owner can turn downloading off without editing the
        # file, and a cached copy must not outlive that choice.
        if not item.can_download:
            raise Unreadable(
                f"{item.name} ({kind.label}): its owner turned off downloading and copying for the people "
                "it is shared with, so its contents cannot be read here"
            )
        needs_ocr = item.mime_type in ("image/png", "image/jpeg", "application/pdf")
        cached = None if needs_ocr else self.cache.get(key)
        if cached is not None:
            # DiskCache writes in place: a read overlapping a write, or a container
            # killed mid-write, leaves half an entry. Read past it, as a miss.
            try:
                return Extracted(**json.loads(cached))
            except (ValueError, TypeError):
                pass
        if kind.how == "export":
            data, filename = self.index.export(item.id, kind.export_as), item.name + kind.extension
        else:
            if item.size is not None and item.size > self.max_bytes:
                raise Unreadable(
                    f"{item.name} ({kind.label}) is larger than the {self.max_bytes // (1024 * 1024)} MB "
                    "this reads; open it in Drive"
                )
            data, filename = self.index.download(item.id, self.max_bytes), item.name
        self._refuse_if_it_unpacks_too_large(item, kind, data)
        try:
            if needs_ocr:
                got = self._read_with_ocr(data, item.mime_type, filename)
            else:
                got = extract(data, filename)
        except UnreadableDocument as error:
            raise Unreadable(str(error)) from None
        if not needs_ocr and not got.unread_pages:
            self.cache.put(key, json.dumps(asdict(got)))
        return got

    def _read_with_ocr(self, data: bytes, mime: str, filename: str) -> Extracted:
        url = os.environ.get("GOVERNANCE_OCR_URL", "http://governance-ocr:8110/extract")
        request = urllib.request.Request(url, data=data, headers={"Content-Type": mime})
        try:
            with urllib.request.urlopen(request, timeout=75) as response:
                result = json.load(response)
        except (OSError, ValueError) as error:
            if mime == "application/pdf":
                native = extract(data, filename)
                return replace(native, text="OCR unavailable. Selectable text only.\n" + native.text, unread_pages=True)
            raise Unreadable("the text recognition service is unavailable") from error
        if result["status"] == "unread":
            raise Unreadable("text recognition could not read the contents")
        pages = result["pages"]
        coverage = f"Read {len(result['read_pages'])} of {pages} pages."
        return Extracted(coverage + "\n" + result["text"], "document",
                         unread_pages=result["status"] == "partial")

    def _refuse_if_it_unpacks_too_large(self, item: DriveItem, kind: Kind, data: bytes) -> None:
        if not data.startswith(b"PK"):
            return
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                total = sum(part.file_size for part in archive.infolist())
        except zipfile.BadZipFile:
            return  # extract says what it is
        if total > self.max_unzipped:
            raise Unreadable(
                f"{item.name} ({kind.label}) unpacks to {total // (1024 * 1024)} MB, more than the "
                f"{self.max_unzipped // (1024 * 1024)} MB this reads; open it in Drive"
            )

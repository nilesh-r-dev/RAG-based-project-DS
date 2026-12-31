"""Extract text without losing the original page or lecture timestamp."""
import io
import json
import math
import re
from dataclasses import dataclass

from pypdf import PdfReader


class InputError(ValueError):
    pass


@dataclass(frozen=True)
class Chunk:
    text: str
    page: int | None = None
    video_number: str | None = None
    title: str | None = None
    start: float | None = None
    end: float | None = None


def split_text(text: str, size=180, overlap=35):
    # Word-based windows: keep paragraph text and page boundaries; bounded overlap.
    if not 0 <= overlap < size:
        raise ValueError("Invalid chunk settings")
    words = re.findall(r"\S+", text.replace("\x00", " "))
    # Bound very long whitespace-free strings too (minimize provider token overflow).
    words = [piece for word in words for piece in (word[i:i+250] for i in range(0, len(word), 250))]
    start = 0
    while start < len(words):
        end = min(start + size, len(words))
        yield " ".join(words[start:end])
        if end == len(words):
            break
        start = end - overlap


def pdf_chunks(data, max_pages, max_chunks):
    if not data.startswith(b"%PDF-"):
        raise InputError("The file is not a valid PDF.")
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise InputError("Password-protected PDFs are not supported.")
        total = len(reader.pages)
        if total > max_pages:
            raise InputError(f"PDF exceeds the {max_pages}-page limit.")
        chunks, skipped = [], []
        for page_no, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ""
            if not text.strip():
                skipped.append(page_no)
            else:
                for chunk in split_text(text):
                    chunks.append(Chunk(chunk, page=page_no))
                    if len(chunks) > max_chunks:
                        raise InputError("PDF is too large to index in one upload. Split it into smaller files.")
    except InputError:
        raise
    except Exception:
        raise InputError("Could not read the PDF. Check that it is not corrupted or encrypted.") from None
    if not chunks:
        raise InputError("No selectable text found. OCR the scanned PDF before uploading it.")
    return chunks, total, skipped


def transcript_chunks(data, max_chunks):
    try:
        records = json.loads(data)["chunks"]
        if not isinstance(records, list):
            raise ValueError()
        chunks, group = [], []
        # Merge short Whisper segments to supply richer context while preserving time ranges.
        def flush():
            if not group:
                return
            first, last = group[0], group[-1]
            for text in split_text(" ".join(r.text for r in group)):
                chunks.append(Chunk(text, video_number=first.video_number, title=first.title,
                                    start=first.start, end=max(r.end for r in group)))
            group.clear()
            if len(chunks) > max_chunks:
                raise InputError("Transcript exceeds the chunk limit. Split it into smaller files.")

        for record in records:
            start, end = float(record["start"]), float(record["end"])
            if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end < start:
                raise ValueError()
            raw = record["text"]
            if not isinstance(raw, str):
                raise ValueError()
            text = raw.strip()
            if not text:
                continue
            item = Chunk(text, video_number=str(record["number"]), title=str(record["title"]), start=start, end=end)
            if group and (
                (item.video_number, item.title) != (group[0].video_number, group[0].title)
                or start < group[-1].start or start - group[-1].end > 30
                or end - group[0].start > 90 or sum(len(r.text.split()) for r in group) + len(text.split()) > 180
            ):
                flush()
            group.append(item)
        flush()
        if not chunks:
            raise InputError("Transcript contains no readable segments.")
        return chunks, None, []
    except InputError:
        raise
    except (ValueError, TypeError, KeyError, OverflowError):
        raise InputError("Invalid transcript JSON. Use the original Whisper chunks format.") from None


VIDEO_MIMES = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
               ".mpeg": "video/mpeg", ".mpg": "video/mpeg", ".avi": "video/x-msvideo"}


def video_chunks(records, filename, max_chunks):
    """Validate ordered, timestamped segments before grouping and embedding."""
    if not isinstance(records, list) or not records:
        raise InputError("No readable speech or on-screen text was detected.")
    converted = []
    last = -1
    for record in records:
        try:
            start, end = float(record["start"]), float(record["end"])
            text = record["text"]
            if not (math.isfinite(start) and math.isfinite(end) and 0 <= start <= end and start >= last and isinstance(text, str)):
                raise ValueError()
            last = start
            if text.strip():
                converted.append({"number": "1", "title": filename, "start": start, "end": end, "text": text})
        except (KeyError, TypeError, ValueError, OverflowError):
            raise InputError("The video transcript contains invalid timestamps. Try a shorter clip.") from None
    return transcript_chunks(json.dumps({"chunks": converted}), max_chunks)

"""Deterministic routing for precise PDF locations and conversational followups."""
import re

from .ingest import InputError

ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
    "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
    "last": "last", "final": "last", "next": "next", "previous": "previous",
}
CARDINALS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
             "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
MAX_PAGE_RANGE = 20
NUMBER = r"(\d{1,6})(?:st|nd|rd|th)?"
PAGE_PREFIX = r"\bpages?\s*(?:(?:number|no\.?|#)\s*)?"


def page_reference(question):
    """Resolve explicitly numbered/ordinal physical PDF pages, not semantic guesses."""
    q = question.casefold()
    # Avoid mistaking the common programming term web page for a PDF locator.
    if re.search(r"\b(?:web|html)\s+pages?\b", q) and not re.search(r"\b(?:pdf|document|book)\b", q):
        return None
    interval = re.search(PAGE_PREFIX + NUMBER + r"\s*(?:[-–—]|to|through)\s*" + NUMBER + r"\b", q)
    if interval:
        start, end = map(int, interval.groups())
        if start < 1 or end < start or end - start + 1 > MAX_PAGE_RANGE:
            raise InputError("Choose a valid range of up to 20 PDF pages at a time.")
        return tuple(range(start, end + 1))
    first_n = re.search(r"\bfirst\s+(\d{1,6})\s+pages\b", q)
    if first_n:
        count = int(first_n.group(1))
        if not 1 <= count <= MAX_PAGE_RANGE:
            raise InputError("Choose up to 20 PDF pages at a time.")
        return tuple(range(1, count+1))
    # Comma/and lists are explicit locations as well ("pages 1, 2 and 3").
    page_list = re.search(PAGE_PREFIX + r"(\d+(?:\s*(?:,|and|&)\s*\d+)+)\b", q)
    if page_list:
        values = tuple(dict.fromkeys(map(int, re.findall(r"\d+", page_list.group(1)))))
        if any(n < 1 for n in values) or len(values) > MAX_PAGE_RANGE:
            raise InputError("Choose valid PDF page numbers, starting at 1 (up to 20 pages).")
        return tuple(sorted(values))
    numbers = [int(m.group(1)) for m in re.finditer(PAGE_PREFIX + NUMBER + r"\b", q)]
    words = re.search(PAGE_PREFIX + r"(" + "|".join(CARDINALS) + r")\b", q)
    if words:
        numbers.append(CARDINALS[words.group(1)])
    numbers += [int(m.group(1)) for m in re.finditer(r"\b(\d{1,6})(?:st|nd|rd|th)\s+pages?\b", q)]
    ordinal = re.search(r"\b(" + "|".join(ORDINALS) + r")\s+pages?\b", q)
    if ordinal:
        location = ORDINALS[ordinal.group(1)]
        if isinstance(location, str):
            return (location,)
        numbers.append(location)
    if numbers:
        if any(n < 1 for n in numbers) or len(set(numbers)) > MAX_PAGE_RANGE:
            raise InputError("Choose valid PDF page numbers, starting at page 1 (up to 20 pages).")
        return tuple(sorted(set(numbers)))
    return None


def followup_question(question):
    return bool(re.fullmatch(
        r"\s*(?:(?:i\s+)?(?:can['’]?t|cant|cannot|don['’]?t|dont|didn['’]?t|did not)\s+understand"
        r"|(?:please\s+)?(?:explain|describe|simplify|elaborate)(?:\s+(?:it|that|this|again|more|in detail|simply|in simple words))*"
        r"|(?:give|show)\s+(?:me\s+)?(?:more\s+|an?\s+)?examples?|continue|more details|why|how so)"
        r"\s*[?.!]*\s*", question, re.I
    ))


def identity_question(question):
    return bool(re.fullmatch(r"\s*(?:(?:what\s+(?:is|s)\s+your|tell\s+me\s+your|your)\s+name|who\s+are\s+you|what['’]s\s+your\s+name)\s*[?.!]*\s*", question, re.I))


def mentioned_documents(question, documents):
    """Only match the actual filename or substantial basename; never invent a document."""
    q = question.casefold()
    matches = []
    for doc in documents:
        name = doc["name"].casefold()
        stem = name.rsplit(".", 1)[0]
        if (name and name in q) or (len(stem) >= 5 and re.search(r"(?<!\w)" + re.escape(stem) + r"(?!\w)", q)):
            matches.append(doc["id"])
    return matches

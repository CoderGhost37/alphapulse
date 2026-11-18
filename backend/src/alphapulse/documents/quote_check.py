"""Whether a quote appears on one stored PDF page, under the declared grammar `quote-check/1`.

A Found result proves presence, never meaning: a quote can leave out a "not", a unit, a year or
a table column and still be found. Nothing here repairs a quote into agreement.

One normalization reads the page and the quote alike. PDFium's line-end mark U+0002 reads as
"-", and each run of whitespace (`str.isspace`) reads as one space. Nothing else changes: no
case, dash, quote-mark, ligature or compatibility folding, and nothing is deleted. So `re-sign`
matches stored `re\\x02sign`, and `resign` does not.

Pages with Unicode default-ignorables, unassigned characters (Cn), format characters (Cf), or
non-whitespace controls (Cc) other than PDFium's U+0002 mark are unsupported. These characters
can hide numeric separators. The character data is pinned to Unicode 15.0.0.

On a supported page, an occurrence is whole unless one of these rules holds at its start or
its end. The page's own start and end never cut.

1. Token characters sit on both sides of the edge.
2. The edge touches a word joiner with tokens directly on both of its sides, or a digit joiner
   with numbers directly on both of its sides.
3. A hyphen is glued to a token and followed by one whitespace run and a token, and the edge is
   at the hyphen or in the run.
4. "." sits directly before a number at the edge, and not directly after a token.
5. The quote starts as a number or currency symbol after any sequence of opening brackets,
   signs, points, spaces and Rs. or three-uppercase-letter labels. Labels
   alone do not count. It ends as a number or numeric suffix before any closing brackets,
   or spaces. Beyond a numeric edge, past one space and at most one currency
   prefix with a space on either side, comes anything but the page edge, a letter or prose
   punctuation.

Rule 5 refuses any symbol it does not name, so some real table cells, footnotes and notation are
refused too. The first whole occurrence in page order is the answer.
"""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

POLICY = "quote-check/1"
UNICODE_VERSION = "15.0.0"
MAX_QUOTE_CHARS = 2000
# Only occurrences the rules refuse count. The search stops at this many.
MAX_PARTIALS = 200
CONTEXT_CHARS = 80

LINE_END_MARK = "\x02"
_WHITESPACE = re.compile(r"\s+")
_WHITESPACE_RUN = re.compile(r"\s{2,}")
# Default_Ignorable_Code_Point outside Cf/Cn, from Unicode 15.0.0 DerivedCoreProperties.txt:
# https://www.unicode.org/Public/15.0.0/ucd/DerivedCoreProperties.txt
_DEFAULT_IGNORABLE_LETTERS_AND_MARKS = re.compile(
    r"[\u034f\u115f-\u1160\u17b4-\u17b5\u180b-\u180d\u180f\u3164"
    r"\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]"
)
_CURRENCY_LABEL = re.compile(r"(?:Rs\.?|[A-Z]{3})(?![A-Za-z])")

# PDFium writes the replacement character for text it could not decode, which may be inside a word.
_TOKEN_EXTRA = frozenset(
    "\N{REPLACEMENT CHARACTER}\N{SUPERSCRIPT PLUS SIGN}\N{SUPERSCRIPT MINUS}"
    "\N{SUBSCRIPT PLUS SIGN}\N{SUBSCRIPT MINUS}"
)
_HYPHENS = frozenset("-\N{HYPHEN}\N{NON-BREAKING HYPHEN}\N{FIGURE DASH}\N{EN DASH}\N{MINUS SIGN}")
_WORD_JOINERS = _HYPHENS | frozenset("/'\N{RIGHT SINGLE QUOTATION MARK}+^\N{MULTIPLICATION SIGN}&")
_DIGIT_JOINERS = frozenset(
    ".,:\N{MIDDLE DOT}\N{ARABIC DECIMAL SEPARATOR}\N{ARABIC THOUSANDS SEPARATOR}"
)
_NUMERIC_SUFFIXES = frozenset(
    "%\N{PER MILLE SIGN}\N{PER TEN THOUSAND SIGN}\N{DEGREE SIGN}\N{PRIME}\N{DOUBLE PRIME}"
    "\N{FULLWIDTH PERCENT SIGN}\N{ARABIC PERCENT SIGN}"
)
_PROSE = frozenset(
    ",.;:!?'\"\N{LEFT SINGLE QUOTATION MARK}\N{RIGHT SINGLE QUOTATION MARK}"
    "\N{LEFT DOUBLE QUOTATION MARK}\N{RIGHT DOUBLE QUOTATION MARK}"
)


class Reason(StrEnum):
    EMPTY = "empty"
    TOO_LONG = "too_long"
    NOT_FOUND = "not_found"
    PARTIAL = "partial"
    TOO_MANY_PARTIALS = "too_many_partials"
    UNSUPPORTED_FORMAT = "unsupported_format"


@dataclass(frozen=True)
class Span:
    """Code-point offsets into the stored page text. `end` is exclusive."""

    start: int
    end: int


@dataclass(frozen=True)
class Found:
    span: Span


@dataclass(frozen=True)
class NotVerified:
    reason: Reason
    # The first occurrence the rules refused. Only a partial result has one.
    partial: Span | None = None

    def __post_init__(self) -> None:
        if (self.reason is Reason.PARTIAL) != (self.partial is not None):
            raise ValueError("only a partial result carries a span")


Result = Found | NotVerified


@dataclass(frozen=True)
class Excerpt:
    """Stored text exactly as the page holds it, CRLF and U+0002 included."""

    before: str
    match: str
    after: str


FOUND_MESSAGE = (
    "This text appears on the stored page as whole words and numbers. Only spaces and line "
    "breaks may differ."
)
_MESSAGES = {
    Reason.UNSUPPORTED_FORMAT: (
        "This page's text is outside this policy's Unicode support. "
        "Check the unchanged PDF instead."
    ),
    Reason.EMPTY: "Type or paste the text to look for.",
    Reason.TOO_LONG: (
        f"A quote can be at most {MAX_QUOTE_CHARS:,} characters. Check a shorter part."
    ),
    Reason.NOT_FOUND: (
        "This text is not on the stored page as typed. Only spaces and line breaks may differ. "
        "Case, punctuation and spelling must match, and a line-end hyphen is typed as the page "
        "shows it."
    ),
    Reason.PARTIAL: (
        "This text appears only as part of a longer word or number, or beside a sign or symbol "
        "that could change what it says. Include the neighbouring text to check it."
    ),
    Reason.TOO_MANY_PARTIALS: (
        f"This text appears inside longer words or numbers {MAX_PARTIALS} times, so the check "
        "stopped there. A whole occurrence may come later on the page. Add a neighbouring word."
    ),
}


def message(result: Result) -> str:
    match result:
        case Found():
            return FOUND_MESSAGE
        case NotVerified(reason=reason):
            return _MESSAGES[reason]


def normalize(text: str) -> str:
    return _WHITESPACE.sub(" ", text.replace(LINE_END_MARK, "-"))


def check(page: str, quote: str) -> Result:
    """The first whole occurrence of `quote` in the stored `page` text, in page order."""
    if len(quote) > MAX_QUOTE_CHARS:
        return NotVerified(Reason.TOO_LONG)
    needle = normalize(quote).strip(" ")
    if not needle:
        return NotVerified(Reason.EMPTY)
    if (
        unicodedata.unidata_version != UNICODE_VERSION
        or _DEFAULT_IGNORABLE_LETTERS_AND_MARKS.search(page) is not None
        or any(
            unicodedata.category(character) in ("Cf", "Cc", "Cn")
            and character != LINE_END_MARK
            and not character.isspace()
            for character in page
        )
    ):
        return NotVerified(Reason.UNSUPPORTED_FORMAT)
    hay = normalize(page)
    numeric_start, numeric_end = _starts_numeric(needle), _ends_numeric(needle)
    starts, ends = _RawOffsets(page), _RawOffsets(page)
    first_partial: Span | None = None
    partials = 0
    at = hay.find(needle)
    while at != -1:
        end = at + len(needle)
        partial = (
            _cuts(hay, at)
            or _cuts(hay, end)
            or (numeric_start and not _quiet_beyond(hay, at - 1, -1))
            or (numeric_end and not _quiet_beyond(hay, end, 1))
        )
        if not partial:
            return Found(Span(starts(at), ends(end - 1) + 1))
        partials += 1
        if partials == MAX_PARTIALS:
            return NotVerified(Reason.TOO_MANY_PARTIALS)
        if first_partial is None:
            first_partial = Span(starts(at), ends(end - 1) + 1)
        at = hay.find(needle, at + 1)
    if first_partial is not None:
        return NotVerified(Reason.PARTIAL, first_partial)
    return NotVerified(Reason.NOT_FOUND)


def excerpt(page: str, span: Span) -> Excerpt:
    """The matched stored text, never shortened, with up to CONTEXT_CHARS on each side."""
    return Excerpt(
        before=page[max(0, span.start - CONTEXT_CHARS) : span.start],
        match=page[span.start : span.end],
        after=page[span.end : span.end + CONTEXT_CHARS],
    )


class _RawOffsets:
    """Stored-text offsets for increasing normalized offsets, from one walk over the page's runs
    of two or more whitespace characters, the only places where normalizing changes length.
    """

    def __init__(self, page: str) -> None:
        self._runs = _WHITESPACE_RUN.finditer(page)
        self._run = next(self._runs, None)
        self._shift = 0

    def __call__(self, offset: int) -> int:
        while self._run is not None and self._run.start() - self._shift < offset:
            self._shift += self._run.end() - self._run.start() - 1
            self._run = next(self._runs, None)
        return offset + self._shift


def _at(text: str, index: int) -> str:
    return text[index] if 0 <= index < len(text) else ""


def _category(character: str) -> str:
    return unicodedata.category(character) if character else ""


def _token(character: str) -> bool:
    return _category(character)[:1] in ("L", "M", "N") or character in _TOKEN_EXTRA


def _number(character: str) -> bool:
    return _category(character).startswith("N")


def _currency(character: str) -> bool:
    return _category(character) == "Sc"


def _sign(character: str) -> bool:
    return _category(character) in ("Pd", "Sm") or character == "."


def _cuts(hay: str, i: int) -> bool:
    """Whether an edge before normalized index `i` splits a word or number, by rules 1 to 4."""
    return (
        _splits_tokens(hay, i)
        or _splits_joined(hay, i)
        or _splits_line_end_hyphen(hay, i)
        or _drops_leading_point(hay, i)
    )


def _splits_tokens(hay: str, i: int) -> bool:
    return _token(_at(hay, i - 1)) and _token(_at(hay, i))


def _splits_joined(hay: str, i: int) -> bool:
    for k in (i - 1, i):
        joiner, left, right = _at(hay, k), _at(hay, k - 1), _at(hay, k + 1)
        if joiner in _WORD_JOINERS and _token(left) and _token(right):
            return True
        if joiner in _DIGIT_JOINERS and _number(left) and _number(right):
            return True
    return False


def _splits_line_end_hyphen(hay: str, i: int) -> bool:
    a, b = _at(hay, i - 1), _at(hay, i)
    return (
        (a in _HYPHENS and _token(_at(hay, i - 2)) and b == " " and _token(_at(hay, i + 1)))
        or (b in _HYPHENS and _token(a) and _at(hay, i + 1) == " " and _token(_at(hay, i + 2)))
        or (a == " " and _at(hay, i - 2) in _HYPHENS and _token(_at(hay, i - 3)) and _token(b))
    )


def _drops_leading_point(hay: str, i: int) -> bool:
    return _at(hay, i - 1) == "." and _number(_at(hay, i)) and not _token(_at(hay, i - 2))


def _starts_numeric(needle: str) -> bool:
    """Recognize decorated numeric notation without removing characters from the match."""
    k = 0
    while k < len(needle):
        character = needle[k]
        if _number(character) or _currency(character):
            return True
        if character == " " or _sign(character) or _category(character) == "Ps":
            k += 1
        else:
            label_end = _currency_end(needle, k)
            if label_end == k:
                return False
            k = label_end
    return False


def _currency_end(text: str, k: int) -> int:
    if _currency(_at(text, k)):
        return k + 1
    label = _CURRENCY_LABEL.match(text, k)
    return label.end() if label is not None else k


def _currency_start(text: str, k: int) -> int:
    for start in range(max(0, k - 3), k + 1):
        if _currency_end(text, start) == k + 1:
            return start
    return k + 1


def _ends_numeric(needle: str) -> bool:
    k = len(needle) - 1
    while k >= 0 and (_category(needle[k]) == "Pe" or needle[k] == " "):
        k -= 1
    return _number(_at(needle, k)) or _at(needle, k) in _NUMERIC_SUFFIXES


def _quiet_beyond(hay: str, i: int, step: int) -> bool:
    """Rule 5: whether the nearest page character from `i` on in direction `step`, past one
    space and at most one currency prefix with its space, is the page edge, a letter or prose
    punctuation. A second currency prefix is not.
    """
    if _at(hay, i) == " ":
        i += step
    currency_edge = _currency_start(hay, i) if step == -1 else _currency_end(hay, i)
    has_currency = currency_edge != (i + 1 if step == -1 else i)
    if has_currency:
        i = currency_edge - 1 if step == -1 else currency_edge
        if _at(hay, i) == " ":
            i += step
        second = _currency_start(hay, i) if step == -1 else _currency_end(hay, i)
        if second != (i + 1 if step == -1 else i):
            return False
    character = _at(hay, i)
    return character == "" or _category(character).startswith("L") or character in _PROSE

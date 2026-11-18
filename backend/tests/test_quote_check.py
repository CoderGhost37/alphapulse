"""quote-check/1: whether a quote appears on one stored page as whole words and numbers.

Every expected result here is written from the grammar in `quote_check`'s docstring, never
taken from a run. The property tests share no edge code with the checker.
"""

import re
import unicodedata
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from alphapulse.documents.quote_check import (
    CONTEXT_CHARS,
    MAX_PARTIALS,
    MAX_QUOTE_CHARS,
    Excerpt,
    Found,
    NotVerified,
    Reason,
    Result,
    Span,
    check,
    excerpt,
    message,
)

F, NF, P, UF = "found", "not_found", "partial", "unsupported_format"


@pytest.mark.parametrize(
    "mark",
    [
        "\u00ad",
        "\u200b",
        "\u2060",
        "\u200d",
        "\ufeff",
        "\x01",
        "\x7f",
        "\u034f",
        "\ufe0f",
        "\u180b",
    ],
)
@pytest.mark.parametrize(
    ("page", "quote"),
    [
        ("Loss \u2212.{mark}5 crore", "{mark}5 crore"),
        ("Loss 5.{mark}5 crore", "{mark}5 crore"),
        ("Paid 5,{mark}000 crore", "{mark}000 crore"),
        ("Loss 5{mark}.5 crore", "Loss 5{mark}"),
        ("un{mark}able to pay", "able to pay"),
        ("safe text elsewhere {mark}", "safe text"),
    ],
)
def test_format_pages_are_explicitly_unsupported(mark: str, page: str, quote: str) -> None:
    page, quote = page.format(mark=mark), quote.format(mark=mark)
    assert check(page, quote) == NotVerified(Reason.UNSUPPORTED_FORMAT)
    assert check(page, page) == NotVerified(Reason.UNSUPPORTED_FORMAT)


def test_every_unsupported_control_or_format_character_refuses_the_page() -> None:
    for codepoint in range(0x110000):
        character = chr(codepoint)
        if (
            unicodedata.category(character) in ("Cf", "Cc", "Cn")
            and not character.isspace()
            and character != "\x02"
        ):
            assert check(f"Unrelated text {character}", "Unrelated text") == NotVerified(
                Reason.UNSUPPORTED_FORMAT
            )


def test_every_unicode_default_ignorable_refuses_the_page() -> None:
    fixture = Path(__file__).parent / "fixtures/unicode/default-ignorable-15.0.0.txt"
    count = 0
    for line in fixture.read_text().splitlines():
        if line.startswith("#") or not line:
            continue
        ends = line.split("..")
        first, last = int(ends[0], 16), int(ends[-1], 16)
        for codepoint in range(first, last + 1):
            mark = chr(codepoint)
            assert check(f"Loss 5.{mark}5 crore", f"{mark}5 crore") == NotVerified(
                Reason.UNSUPPORTED_FORMAT
            )
            count += 1
    assert count == 4174


def test_the_policy_unicode_version_is_reviewed_with_python_upgrades() -> None:
    assert unicodedata.unidata_version == "15.0.0", "Review quote-check/1 before upgrading Unicode"


def test_an_unreviewed_unicode_runtime_cannot_accept_a_quote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(unicodedata, "unidata_version", "unreviewed")
    assert check("Plain text", "Plain text") == NotVerified(Reason.UNSUPPORTED_FORMAT)


def outcome(result: Result) -> str:
    return "found" if isinstance(result, Found) else result.reason.value


def span_of(result: Result) -> Span | None:
    return result.span if isinstance(result, Found) else result.partial


# Each rule has a case it refuses and a whole case beside it that it must not refuse.
RULES = {
    "1 token on both sides": [
        ("the manifestation of", "the manifest", P),
        ("the manifest of", "the manifest", F),
        ("growth in India4 is", "growth in India", P),
        ("the cafe\u0301 opened", "the cafe", P),
        ("grew \u0968\u0966\u0968\u096b", "grew \u0968\u0966\u0968", P),
        ("text \ufffdcorrupt here", "corrupt here", P),
        ("text \ufffd corrupt here", "corrupt here", F),
    ],
    "2 joiner between tokens or numbers": [
        ("Please re\x02sign the contract.", "Please re", P),
        ("Please re\x02sign the contract.", "sign the contract.", P),
        ("the company's results", "the company", P),
        ("He said 'yes' today", "yes", F),
        ("For FY 2026-27 the GDP", "For FY 2026", P),
        ("selling 3,76,722 motorcycles", "selling 3,76", P),
        ("on 24/02/2022 it", "02/2022 it", P),
        ("at 10:30 IST", "30 IST", P),
        ("in 2024, growth was 6.5 percent", "in 2024", F),
    ],
    "3 line-end hyphen": [
        ("rising non-\r\nperforming assets", "performing assets", P),
        ("rising non-\r\nperforming assets", "rising non", P),
        ("rising non-\r\nperforming assets", "rising non-", P),
        ("rising non-\r\nperforming assets", "rising non- performing assets", F),
        ("Kushagra said - well, fine", "Kushagra said", F),
        ("Kushagra said - well, fine", "well, fine", F),
    ],
    "4 leading decimal point": [
        ("by .5 percent", "5 percent", P),
        ("by .5 percent", ".5 percent", F),
        ("risk shocks.10 All shocks", "10 All shocks", F),
    ],
    "5 numeric edge": [
        ("Loss was \u2212 5 percent.", "5 percent.", P),
        ("Loss was \u2212 5 percent.", "\u2212 5 percent.", F),
        ("Loss was (5%) this year.", "5%", P),
        ("Loss was (5%) this year.", "(5%)", F),
        ("up ~20% YoY", "20% YoY", P),
        ("margins at 23.7 % now", "margins at 23.7", P),
        ("margins at 23.7% now", "margins at 23.7%", F),
        ("GDP 6.5 7.0 7.2", "7.0", P),
        ("Total 1 234 crore.", "234 crore.", P),
        ("Total 1 234 crore.", "Total 1", P),
        ("Total 1 234 crore.", "Total 1 234 crore.", F),
        ("Total 1\u202f234 crore.", "234 crore.", P),
        ("spent \u20b97,422 crore on", "7,422 crore", F),
        ("spent \u20b97,422 crore on", "\u20b97,422 crore", F),
        ("Loss was \u2212\u20b95 crore.", "\u20b95 crore.", P),
        ("Loss was \u2212.5 crore.", ".5 crore.", P),
    ],
}

# The parent's corrections to rule 5: a currency sign must not hide what is beyond it, and a
# sign may stand apart from its number.
CURRENCY_AND_SIGN = [
    ("Loss \u2212Rs. (5) crore", "Rs. (5) crore", P),
    ("Loss \u2212Rs. \u22125 crore", "Rs. \u22125 crore", P),
    ("Loss \u2212USD\u200b5", "USD\u200b5", UF),
    ("Loss \u2212Rs. .5 crore", "Rs. .5 crore", P),
    ("Loss Rs. (5) crore", "Rs. (5) crore", F),
    ("Loss Rs. \u22125 crore", "Rs. \u22125 crore", F),
    ("Loss USD\u200b5", "USD\u200b5", UF),
    ("Loss Rs. .5 crore", "Rs. .5 crore", F),
    ("Loss \u2212Rs. (5) crore", "\u2212Rs. (5) crore", F),
    ("salary \u20b9pay", "\u20b9pay", F),
    ("salary (\u20b9pay)", "\u20b9pay", P),
    ("a\u0301.5 crore", "5 crore", F),
    ("Loss \u2212Rs. 5 crore", "Rs. 5 crore", P),
    ("Loss \u2212Rs. 5 crore", "5 crore", P),
    ("Loss \u2212 INR 5 crore", "INR 5 crore", P),
    ("Loss \u2212 INR 5 crore", "5 crore", P),
    ("Loss \u2212USD 5 crore", "USD 5 crore", P),
    ("Loss \u2212(5)", "(5)", P),
    ("Loss \u2212((5))", "((5))", P),
    ("Loss \u2212(₹5)", "(₹5)", P),
    ("Total (5) \u2212 6", "Total (5)", P),
    ("Total Rs. 5 crore", "Rs. 5 crore", F),
    ("Total Rs. 5 crore", "5 crore", F),
    ("Total INR 5 crore", "INR 5 crore", F),
    ("Total INR 5 crore", "5 crore", F),
    ("Total (5)", "(5)", F),
    ("Loss \u2212(5)", "\u2212(5)", F),
    ("Loss was \u2212\u20b95 crore.", "5 crore.", P),
    ("Loss was \u2212 \u20b9 5 crore.", "5 crore.", P),
    ("Loss was \u2212\u00a0\u20b9\r\n5 crore.", "5 crore.", P),
    ("Range 1 - 5 crore.", "- 5 crore.", P),
    ("Range 1 \u2212 \u20b9 5 crore.", "\u2212 \u20b9 5 crore.", P),
    ("Loss was \u2212 \u20b9 5 crore.", "\u2212 \u20b9 5 crore.", F),
    ("spent \u20b9 7,422 crore on", "7,422 crore", F),
    ("spent \u20b97,422 crore on", "\u20b97,422 crore", F),
    ("paid $\u20b9 5 here", "5 here", P),
    ("costs 5 \u20b9 6 now", "costs 5", P),
    ("costs 5 \u20b9. Then", "costs 5", F),
]


@pytest.mark.parametrize(
    ("page", "quote"),
    [
        ("• GDP growth slowed.", "GDP growth slowed."),
        ("2026 GDP growth slowed.", "GDP growth slowed."),
        ("(RBI)", "RBI"),
        ("(WEO.)", "WEO."),
    ],
)
def test_an_acronym_without_an_amount_is_not_a_numeric_prefix(page: str, quote: str) -> None:
    start = page.index(quote)
    assert check(page, quote) == Found(Span(start, start + len(quote)))


# A sign or minus separated from the number by any whitespace still belongs to it.
OMITTED_MINUS = [
    ("Loss was \u2212 5 percent.", "5 percent.", P),
    ("Loss was \u2212\u00a05 percent.", "5 percent.", P),
    ("Loss was \u2212\n 5 percent.", "5 percent.", P),
    ("Loss was \u2212\r\n    5 percent.", "5 percent.", P),
    ("Loss was \u2212\u200b5 crore.", "5 crore.", UF),
]

# What the PDF spike's matchers accepted wrongly, and the plan's fuzzy rule with them.
SPIKE_REGRESSIONS = [
    ("Revenue was 1-\r\n2 crore.", "Revenue was 12 crore.", NF),
    ("Revenue was 1\x022 crore.", "Revenue was 12 crore.", NF),
    ("Revenue was 1\x022 crore.", "Revenue was 1-2 crore.", F),
    ("Revenue was 12 crore.", "Revenue was 1", P),
    ("The mani\x02festation supported brand\x02building.", "The manifestation supported", NF),
    (
        "The mani\x02festation supported brand\x02building.",
        "The mani-festation supported brand-building.",
        F,
    ),
    ("Range 1-\r\n2 crore.", "Range 1", P),
    ("Range 1-\r\n2 crore.", "2 crore.", P),
    ("Range 1-\r\n2 crore.", "Range 1- 2 crore.", F),
    ("price was $67.74 in 2025", "price was $67.7", P),
    ("price was $67.74 in 2025", "price was $67.47", NF),
    ("price was $67.74 in 2025", "67.74 in 2025", F),
    ("grew 21.5 percent", "1.5 percent", P),
    ("sold 12,345 units", "2,345 units", P),
    ("sold 12,345 units", "345 units", P),
    ("an area of 10\u00b2 km", "an area of 10", P),
    ("an area of 10\u00b2 km", "an area of 102 km", NF),
    ("a rate of 1.5e-3 here", "a rate of 1.5", P),
    ("a rate of 1.5\u00d710\u207b\u00b3 here", "a rate of 1.5\u00d710", P),
    ("range 4\u20135 percent", "5 percent", P),
    ("range 4 \u2013 5 percent", "range 4", P),
    ("rose 12 points", "rose 1 2 points", NF),
    ("forces\u2014geopolitics and technology\u2014are", "geopolitics and technology", F),
]

# Nothing is folded: each of these differs from the page in one character class.
NO_FOLDING = [
    ("Please re\x02sign the contract.", "Please resign the contract.", NF),
    ("Please re\x02sign the contract.", "Please re-sign the contract.", F),
    ("Please re\x02sign the contract.", "Please re\u2010sign the contract.", NF),
    ("\ufb01nance ministry", "finance ministry", NF),
    ("Growth slowed", "growth slowed", NF),
    ("fell \u20130.5 percent", "fell -0.5 percent", NF),
    ("the \u201ccore\u201d rate", 'the "core" rate', NF),
    ("\uff47\uff52\uff4f\uff57\uff54\uff48 here", "growth here", NF),
    ("growth\u200bis slow", "growth is slow", UF),
]

WHITESPACE = [
    ("growth is projected\r\nat 3.1 percent", "projected  \n at\t3.1 percent", F),
    ("growth\u00a0is\u202fslow\u3000now", "growth is slow now", F),
    ("growth\x1cis\x1fslow", "growth is slow", F),
    ("growth is slow", "  growth\r\n is slow \t", F),
    ("growth is slow", "growthis slow", NF),
]


def cases(*tables: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    return [row for table in tables for row in table]


@pytest.mark.parametrize(
    ("page", "quote", "expected"),
    [pytest.param(*row, id=f"rule {rule}") for rule, rows in RULES.items() for row in rows],
)
def test_each_edge_rule_refuses_a_split_and_keeps_a_whole_occurrence(
    page: str, quote: str, expected: str
) -> None:
    assert outcome(check(page, quote)) == expected


@pytest.mark.parametrize(
    ("page", "quote", "expected"),
    cases(CURRENCY_AND_SIGN, OMITTED_MINUS, SPIKE_REGRESSIONS, NO_FOLDING, WHITESPACE),
)
def test_known_counterexamples(page: str, quote: str, expected: str) -> None:
    assert outcome(check(page, quote)) == expected


def test_a_found_span_is_raw_code_point_offsets_into_the_stored_text() -> None:
    page = "x\r\n\r\n  The mani\x02festation \r\n went on. \U0001d7cf\U0001d7d0 growth here"

    found = check(page, "The mani-festation went on.")
    astral = check(page, "growth here")

    assert found == Found(Span(7, 37))
    assert page[7:37] == "The mani\x02festation \r\n went on."
    assert astral == Found(Span(41, 52))
    assert page[41:52] == "growth here"


def test_a_partial_result_carries_the_first_refused_occurrence() -> None:
    page = "Revenue was 12 crore,\r\nthen Revenue  was 13 crore."

    result = check(page, "Revenue was 1")

    assert result == NotVerified(Reason.PARTIAL, Span(0, 13))


def test_an_early_partial_never_hides_a_later_whole_occurrence() -> None:
    page = "was 12 crore, then was 1 crore"

    assert check(page, "was 1") == Found(Span(19, 24))


def test_overlapping_occurrences_are_each_checked_in_page_order() -> None:
    page = "bna na na"

    assert check(page, "na na") == Found(Span(4, 9))


def test_the_first_whole_occurrence_wins() -> None:
    page = "growth is slow. Later, growth is slow."

    assert check(page, "growth is slow") == Found(Span(0, 14))


def test_two_hundred_refused_occurrences_stop_the_search() -> None:
    whole_after = "ab " * (MAX_PARTIALS - 1) + "b"
    capped = "ab " * MAX_PARTIALS + "b"
    only_partials = "ab " * (MAX_PARTIALS - 1)

    assert check(whole_after, "b") == Found(Span(len(whole_after) - 1, len(whole_after)))
    assert check(capped, "b") == NotVerified(Reason.TOO_MANY_PARTIALS)
    assert check(only_partials, "b") == NotVerified(Reason.PARTIAL, Span(1, 2))


def test_quote_length_counts_raw_code_points_before_normalizing() -> None:
    page = "a growth story"
    longest = "growth" + " " * (MAX_QUOTE_CHARS - len("growth"))

    assert check(page, longest) == Found(Span(2, 8))
    assert check(page, longest + " ") == NotVerified(Reason.TOO_LONG)
    assert check(page, "\U0001d7cf" * MAX_QUOTE_CHARS) == NotVerified(Reason.NOT_FOUND)
    assert check(page, "\U0001d7cf" * (MAX_QUOTE_CHARS + 1)) == NotVerified(Reason.TOO_LONG)


@pytest.mark.parametrize("quote", ["", " ", "\r\n\t\u3000\u00a0"])
def test_a_quote_of_only_whitespace_is_empty(quote: str) -> None:
    assert check("any page", quote) == NotVerified(Reason.EMPTY)


def test_an_empty_page_finds_nothing() -> None:
    assert check("", "anything") == NotVerified(Reason.NOT_FOUND)


def test_a_lone_surrogate_in_a_quote_is_not_found_rather_than_an_error() -> None:
    assert check("growth here", "gro\ud800wth") == NotVerified(Reason.NOT_FOUND)


def test_an_excerpt_is_the_stored_text_with_bounded_context_and_an_uncut_match() -> None:
    before = "\U0001f4c8" * (CONTEXT_CHARS + 5)
    gap = " \r\n" * 5000
    page = f"{before}start{gap}end\r\n{'x' * (CONTEXT_CHARS + 5)}"

    result = check(page, "start end")

    assert isinstance(result, Found)
    assert excerpt(page, result.span) == Excerpt(
        before="\U0001f4c8" * CONTEXT_CHARS,
        match=f"start{gap}end",
        after="\r\n" + "x" * (CONTEXT_CHARS - 2),
    )


def test_an_excerpt_at_the_page_edges_has_what_context_exists() -> None:
    page = "a\x02b"
    result = check(page, "a-b")

    assert isinstance(result, Found)
    assert excerpt(page, result.span) == Excerpt(before="", match="a\x02b", after="")


def test_only_a_partial_result_carries_a_span() -> None:
    with pytest.raises(ValueError, match="only a partial"):
        NotVerified(Reason.PARTIAL)
    with pytest.raises(ValueError, match="only a partial"):
        NotVerified(Reason.NOT_FOUND, Span(0, 1))


def test_every_result_has_its_own_message() -> None:
    results: list[Result] = [
        Found(Span(0, 1)),
        NotVerified(Reason.PARTIAL, Span(0, 1)),
        *(NotVerified(reason) for reason in Reason if reason is not Reason.PARTIAL),
    ]
    messages = [message(result) for result in results]

    assert all(messages)
    assert len(set(messages)) == len(results)
    assert str(MAX_PARTIALS) in message(NotVerified(Reason.TOO_MANY_PARTIALS))
    assert f"{MAX_QUOTE_CHARS:,}" in message(NotVerified(Reason.TOO_LONG))


def test_pages_at_the_parse_limit_end_in_a_result() -> None:
    """Three million characters, the most a parse stores, in the shapes that cost the most:
    every character in a whitespace run, every occurrence refused, and periodic text.
    """
    size = 3_000_000
    crlf = ("a\r\n" * (size // 3))[: size - 9] + " end here"
    refusals = ("ab " * (size // 3))[:size]
    periodic = "ab" * (size // 2)

    assert check(crlf, "end here") == Found(Span(size - 8, size))
    assert check(refusals, "b") == NotVerified(Reason.TOO_MANY_PARTIALS)
    assert check(periodic, "ab" * 1000) == NotVerified(Reason.TOO_MANY_PARTIALS)


# Property tests. Pages mix the characters the grammar cares about, so whole, partial and
# missing occurrences all come up.
ALPHABET = st.sampled_from(
    [
        *"ab12.,-",
        " ",
        "\r\n",
        "\n",
        "\t",
        "\u00a0",
        "\u3000",
        "\x02",
        "\u2212",
        "\u20b9",
        "\u0301",
        "\U0001d7cf",
        "\ufffd",
    ]
)
PAGES = st.lists(ALPHABET, max_size=60).map("".join)
_SPACES = re.compile(r"\s+")


def plain(text: str) -> str:
    """The grammar's normalization, written again here: the mark reads as "-" and whitespace
    runs read as one space.
    """
    return _SPACES.sub(" ", text.replace("\x02", "-")).strip(" ")


@st.composite
def page_and_quote(draw: st.DrawFn) -> tuple[str, str]:
    page = draw(PAGES)
    if page and draw(st.booleans()):
        start = draw(st.integers(0, len(page) - 1))
        end = draw(st.integers(start + 1, len(page)))
        piece = page[start:end].replace("\x02", "-")
        quote = _SPACES.sub(lambda _: draw(st.sampled_from([" ", "\r\n", "  \t"])), piece)
    else:
        quote = draw(st.lists(ALPHABET, max_size=8).map("".join))
    return page, quote


@settings(max_examples=2000)
@given(page_and_quote())
def test_a_reported_span_is_stored_text_that_reads_as_the_quote(
    page_quote: tuple[str, str],
) -> None:
    page, quote = page_quote
    result = check(page, quote)
    span = span_of(result)

    if outcome(result) in (F, P):
        assert span is not None
        matched = page[span.start : span.end]
        assert 0 <= span.start < span.end <= len(page)
        assert not matched[0].isspace() and not matched[-1].isspace()
        assert plain(matched) == plain(quote)
    else:
        assert span is None


@settings(max_examples=2000)
@given(page_and_quote())
def test_a_reason_matches_what_the_page_and_quote_hold(page_quote: tuple[str, str]) -> None:
    page, quote = page_quote
    result = check(page, quote)
    needle = plain(quote)

    if outcome(result) == NF:
        assert needle and needle not in plain(page)
    if outcome(result) == "empty":
        assert not needle
    if needle and needle in plain(page):
        assert outcome(result) in (F, P, "too_many_partials", UF)

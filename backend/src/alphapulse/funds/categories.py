"""The category a scheme is compared within.

AMFI's NAV file spells one SEBI category two ways, by AMC: "Equity Scheme - Flexi Cap Fund"
and "Equity Schemes - Flexi Cap Fund", and likewise for hybrid schemes. Dropping the plural of
the group and ignoring case and spacing joins those. Categories named differently, such as
"Debt Scheme - Short Duration Fund" and "Income/Debt Oriented Schemes - Short Term Fund",
stay apart: telling whether two names are one category would be a guess.
"""

from collections.abc import Iterable


def peer_category(category: str | None) -> str | None:
    if not category or not category.strip():
        return None
    group, separator, rest = category.partition(" - ")
    group = " ".join(group.split())
    if group.casefold().endswith(" schemes"):
        group = group[:-1]
    return " ".join(f"{group}{separator}{rest}".split()).casefold()


def raw_categories(categories: Iterable[str | None]) -> dict[str, list[str]]:
    """Each peer category with the category texts that map to it, most common first when
    `categories` repeats them.
    """
    counts: dict[str, dict[str, int]] = {}
    for category in categories:
        key = peer_category(category)
        if key is not None and category is not None:
            texts = counts.setdefault(key, {})
            texts[category] = texts.get(category, 0) + 1
    return {
        key: sorted(texts, key=lambda text: (-texts[text], text)) for key, texts in counts.items()
    }

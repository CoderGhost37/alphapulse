"""Match the scheme named on a portfolio sheet to a scheme in AMFI's master."""

import difflib
import re

from scheme_master import Scheme

JOINED = {
    "flexicap": "flexi cap",
    "midcap": "mid cap",
    "smallcap": "small cap",
    "largecap": "large cap",
    "multicap": "multi cap",
    "bluechip": "blue chip",
    "taxsaver": "tax saver",
    "multiasset": "multi asset",
    "largemidcap": "large mid cap",
    "nifty50": "nifty 50",
}
DROPPED = {"fund", "scheme", "the", "plan", "mutual", "and", "of", "an", "a", "mf"}


def normalise(text: str) -> str:
    text = re.sub(r"\(.*?\)", " ", text.lower())
    text = re.sub(r"[^a-z0-9]+", " ", text.replace("&", " and "))
    words = []
    for word in text.split():
        words.extend(JOINED.get(word, word).split())
    return " ".join(word for word in words if word not in DROPPED)


def match_scheme(title_lines: list[str], fallbacks: list[str], schemes: list[Scheme]) -> tuple[Scheme, str] | None:
    """Pick the AMC scheme a statement belongs to.

    `title_lines` are the text above the statement's header row, top to bottom. The line
    nearest the header that names a scheme decides, because a stacked sheet carries the
    previous scheme's footer above the next scheme's title. Within a line the longest
    name wins, so "Mid Cap Opportunities" beats "Mid Cap". `fallbacks` (the sheet and
    file names) are tried next. Without a whole name anywhere, the closest name wins
    when it is close and clearly ahead of the runner-up.
    """
    names = {normalise(s.name): s for s in schemes}
    lines = [normalise(line) for line in [*reversed(title_lines), *fallbacks] if line]
    for line in lines:
        padded = f" {line} "
        found = [name for name in names if name and f" {name} " in padded]
        if found:
            return names[max(found, key=len)], "name in title"
    scored = sorted(
        ((difflib.SequenceMatcher(None, line, name).ratio(), scheme) for line in lines for name, scheme in names.items()),
        key=lambda pair: -pair[0],
    )
    if scored and scored[0][0] >= 0.9 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.03 or scored[1][1] == scored[0][1]):
        return scored[0][1], f"close name {scored[0][0]:.2f}"
    return None

"""Whether two names for a fund house name the same one. A CAS heads a folio "HDFC Mutual Fund",
AMFI's file "HDFC Mutual Fund", and Kushagra may have typed "HDFC" for a folio entered by hand.
An AMC that was renamed, such as IDFC to Bandhan, keeps its old name on old statements.
"""

import re

# Words that say only that it is a fund house.
_NOISE = frozenset(
    {
        "mutual",
        "fund",
        "funds",
        "mf",
        "asset",
        "management",
        "managers",
        "company",
        "co",
        "ltd",
        "limited",
        "pvt",
        "private",
        "india",
        "amc",
        "the",
    }
)
# A former name and the name it took, both as `key` leaves them.
RENAMED = {
    "idfc": "bandhan",
    "iifl": "360 one",
    "l and t": "hsbc",
    "indiabulls": "groww",
    "yes": "whiteoak capital",
    "birla sun life": "aditya birla sun life",
    "essel": "navi",
    "principal": "sundaram",
    "reliance": "nippon",
    "dsp blackrock": "dsp",
    "bnp paribas": "baroda bnp paribas",
    "baroda": "baroda bnp paribas",
    "union kbc": "union",
    "ppfas": "parag parikh",
}


def key(name: str) -> str:
    """The name with case, punctuation and fund-house words gone, under its current name."""
    words = re.sub(r"[^a-z0-9]+", " ", name.lower().replace("&", " and ")).split()
    core = " ".join(word for word in words if word not in _NOISE)
    return RENAMED.get(core, core)


def same(first: str, second: str) -> bool | None:
    """True when both name one fund house, False when they name two, and None when that cannot
    be told, as with "Kotak" and "Kotak Mahindra".
    """
    one, two = key(first).split(), key(second).split()
    if not one or not two:
        return None
    if one == two:
        return True
    short, long = sorted((one, two), key=len)
    return None if long[: len(short)] == short else False

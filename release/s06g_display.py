"""Plain-language view of Table S06g (decisions of the authors) for the Supplement document.

The CSV keeps the full record (topic, decision code, implementation, where it is written). The document shows, for the
decisions of 27 and 29 October 2026, what was decided in words, without the internal decision codes.
"""
import re

ACTION = {"drop": "excluded", "drop (all)": "all of it excluded", "split": "split: only some of its features or samples excluded",
          "drop_unfrozen": "its unfrozen holes excluded"}
RULES = {
    "R01": "more spellings of water-bearing ground are recognised (H2O, H20, 'water at', seepage); a Yukon water-table depth counts as water-bearing",
    "R02": "a hole whose only frozen layer the log itself calls seasonal frost, with unfrozen ground below it, is excluded",
    "R03": "a 'Material Not Frozen' row at the surface (0-0.08 m) of an OF 4924 hole is not read as a statement on the frozen state of the hole",
    "R04": "October counts as a winter month for holes drilled in winter (October to April)",
    "R05": "an organic carbon estimated from loss on ignition never moves a sample out of organic material; only a measured carbon does (about 500 samples reverted)",
    "R06": "chemistry of lab extracts and leachates is stored as sediment-extract values, not as in-situ pore water",
}


def first_sentence(s, n=220):
    s = re.sub(r"\s+", " ", s or "").strip()
    m = re.match(r"(.+?[.;])(\s|$)", s)
    s = m.group(1) if m else s
    return s if len(s) <= n else s[: n - 1].rsplit(" ", 1)[0] + " ..."


def decided(row):
    i = row["id"]
    if i in RULES:
        return f"{row['topic'].replace('Rule: ', '')}: {RULES[i]}"
    if re.fullmatch(r"D\d+b?", i):
        return f"{row['topic']}: {ACTION.get(row['decision'], row['decision'])}"
    return first_sentence(row["implementation"])


def display(D):
    """Rows of the decisions of 27 and 29 October with columns date, id, decided, n_samples."""
    S = D[D.id.str.fullmatch(r"(D\d+b?|R0\d|[A-I])")].copy()
    S["decided"] = S.apply(decided, axis=1)
    return S[["date", "id", "decided", "n_samples"]]

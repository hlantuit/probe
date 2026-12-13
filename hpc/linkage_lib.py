"""Pure helpers of hpc/linkage.py (no database, standard library only): label normalisation and comparison, dates, geometry, a
multi-level spatial index, depth-profile and value comparison, the documented evidence weights, a union-find that refuses to merge two
things a source holds apart.

Nothing here reads or writes the database; hpc/tests/test_linkage.py exercises every function on synthetic cases.

Evidence weights are in BITS (log2 likelihood ratios in the Fellegi-Sunter sense): w = log2(m / u) for an agreement, log2((1-m)/(1-u))
for a disagreement, with m the probability that the field agrees for a TRUE match and u the probability that it agrees for a random
non-match. Where u can be measured from the database (label rarity, local feature density, value rarity) it is, so a rare label counts
for more than "1" or "BH-1". Where it cannot, a constant from WEIGHTS is used. Every constant is listed in WEIGHTS and written into
summary_linkage.json, so a reader can recompute any score by hand.
"""
from __future__ import annotations

import bisect
import math
import re
import unicodedata
from collections import defaultdict

RULES_VERSION = "linkage_rules_v3"          # v2 2026-10-14: no probable on name + place alone; values mostly differ -> possible
                                            # v3 2026-11-04: value-identity channel for samples; a same_as whose values contradict -> possible

# =================================================================================================================
# documented constants (everything the scoring uses; written verbatim into summary_linkage.json)
# =================================================================================================================
WEIGHTS = {
    # ---- label (name) agreement: bits = clamp(log2(M_LABEL / u), LABEL_MIN, LABEL_MAX), u = rarity of the key among all features;
    # the tier shifts the bits down (the weaker the tier, the more a coincidence is expected)
    "M_LABEL": 0.90,
    "label_u_floor_features": 1.0,            # u = max(count - 1, floor) / (N - 1)
    "label_bits_max": 14.0,
    "label_bits_min": 1.0,
    "label_tier_shift": {"0_raw_equal": 0.0, "1_normalised_equal": 0.0, "2_generic_words_dropped": -1.0,
                         "3_prefix_or_translit_alias": -2.5, "4_typo_or_confusable": -6.0, "5_token_subset": -8.0},
    "label_generic_cap_bits": 2.0,            # label made of digits only, 1-2 characters, or a generic word: capped
    "label_typo_cap_bits": 5.0, "label_subset_cap_bits": 3.0,      # below the informative threshold of 6: never a label channel on their own
    "label_both_specific_differ": -3.0,       # both names specific (not generic) and no tier matches
    "label_generic_count": 60,                # a key held by this many features or more is generic
    # ---- location: bits = log2(M_LOC / P_coincidence) for d <= combined uncertainty; P = local feature density * pi * Rc^2
    "M_LOC": 0.95,
    "loc_p_min": 1e-3,                        # caps an agreement at log2(0.95/0.001) = 9.9 bits
    "loc_near_factor": 3.0,                   # Rc < d <= 3 Rc : a conflict that a label or a profile can still outweigh
    "loc_near_bits": -2.0,
    "loc_far_bits": -6.0,                     # d > 3 Rc
    "loc_uninformative_combined_m": 20000.0,  # Rc above this: location says nothing (0 bits), it is neither agreement nor conflict
    "spatial_zmax": 2.0,                      # spatial blocking: d <= 2 x combined uncertainty
    "spatial_max_combined_m": 20000.0,
    "density_floor_per_km2": 0.011,
    # ---- type of sampling feature
    "type_same": 1.0, "type_compatible": 0.5, "type_neutral": 0.0, "type_incompatible": -2.0,
    # ---- dates (the coarser precision of the two decides)
    "date_same_day": 2.0, "date_same_month": 1.5, "date_same_year": 1.0, "date_differ_years_2plus": -1.5,
    # ---- campaign / expedition (PANGAEA campaign label)
    "campaign_same": 2.5, "campaign_differ": -0.3,
    # ---- depth profiles (matched 1:1 within tolerance)
    "depth_set_3plus_80pct": 4.0, "depth_set_irregular_bonus": 1.0, "depth_set_3plus_50pct": 2.5, "depth_set_2": 1.5,
    "depth_single_match": 1.0, "depth_no_match_overlap": -2.0, "depth_unit_factor_multiplier": 0.6,
    "depth_tol_abs_m": 0.011, "depth_tol_rel": 0.02,
    # ---- value fingerprints
    "fp_bits_per_value_max": 12.0, "fp_bits_per_value_min": 0.2, "fp_pair_top_k": 3, "fp_pair_cap": 12.0, "fp_total_cap": 20.0,
    "fp_m_same": 0.6,                         # P(two reports of the SAME sample agree within rounding): a re-measurement often does not
    "fp_differ_floor": -30.0,                 # every disagreeing value costs log2(1 - fp_m_same) = -1.32 bits, down to this floor
    "fp_contradict_llr": -10.0,               # log-likelihood ratio of ALL compared values below this: the values say 'different samples'
    "composite_replicate_fraction": 0.3,
    "depth_p0_floor": 0.02, "depth_p0_ceiling": 0.95, "depth_m_same": 0.9,
    # ---- elevation, country
    "elev_agree_3m": 1.0, "elev_conflict_50m": -1.5, "country_differ": -3.0,
    # ---- source chain (max over source pairs, never summed)
    "chain_same_article": 2.0, "chain_cites": 2.5, "chain_cites_via_citation_table": 3.0, "chain_same_collection": 1.5,
    "chain_shared_authors": 1.0, "chain_cap": 3.0,
    # ---- hard identifiers (IGSN, alternate identifier of a persistent scheme)
    "hard_id": 15.0,
    # ---- classification
    "class_rules": {
        "certain": "location agrees (d <= combined uncertainty) AND >= 3 informative channels agree among {label, location, depth set, "
                   "value fingerprint, campaign/date, source chain} (or a hard identifier agrees) AND no veto AND score >= 18 bits",
        "probable": ">= 2 informative channels agree (location may be missing when the value fingerprint is >= 8 bits) AND no veto AND "
                    "score >= 10 bits",
        "possible": "score >= 5 bits and at least one of label / location / value fingerprint agrees, or a veto stopped a higher class",
        "contradiction": "when the values of the matched samples disagree far more than chance allows (log-likelihood ratio of all compared values "
                         "below -10 bits, e.g. 14 agreeing against 393 differing) the pair is never above possible: neighbouring cores of one lake "
                         "share depth grids and a few coincident values, they are not one core",
        "values_mostly_differ": "more of the compared values differ than agree at the matched samples (a core measured again, or neighbours): "
                                "not above probable, whatever label, place and depths say; the counts are in conflict_note",
        "composite": "a feature that matches two or more features which are distinct from each other (their names differ and no rule links "
                     "them) is a composite or compilation record: no feature-level link, only sample-level links where depth and values agree",
        "veto": "feature types in different groups cap the class at probable; country codes differ (and the places do not agree) cap it at "
                "possible; a location conflict (d > 3 x combined uncertainty) caps it at possible unless a hard id or a value fingerprint of >= 12 "
                "bits agrees (then probable, with the conflict in conflict_note); names that differ while both are specific cap it at possible "
                "unless a fingerprint of >= 12 bits or a depth set + location agree; a source that lists the two features as separate rows "
                "means they are never candidates",
        "value_identity": "two samples of different sources at the same place (0.01 deg, or within their location radii) and the same depth "
                          "(top and bottom within 1 cm) that share >= 3 identical non-integer values (4 decimals), or >= 2 when every shared value "
                          "is identical and one is non-integer, and no value that disagrees beyond rounding: probable at the sample level, "
                          "whether or not their features are linked (a sample copied into a compilation or into another version of a database); "
                          "ratio variables (C/N, TOC/TN, any *_ratio*) neither count nor veto",
        "value_contradiction": "two samples held as one by a certain or probable same_as of any rule that share a variable whose values differ by "
                               "more than 10 % and more than the rounding (value / mean only, no questionable or bad values, no ratio variables; grain-size classes "
                               "and other variables a source gives in several columns are compared column by column): held at possible by a "
                               "superseding row of the same asserter, the contradiction in conflict_note",
    },
    "score_certain": 18.0, "score_probable": 10.0, "score_possible": 5.0,
    "informative_min_bits": {"label": 6.0, "location": 3.0, "depth": 2.5, "values": 5.0, "campaign_date": 2.5, "chain": 2.0},
    "fp_veto_override_bits": 12.0,
    "ambiguity_margin_bits": 4.0,             # a feature has two candidates from one source: the best must lead by this much
    # ---- value identity of samples, and contradicting values of linked samples (rules value_identity / value_contradiction above)
    "value_identity_max_deg": 0.01, "value_identity_depth_tol_m": 0.01, "value_identity_decimals": 4,
    "value_identity_min_identical": 3,        # identical non-integer values
    "value_identity_min_identical_all": 2,    # identical values when every shared value is identical (one of them non-integer)
    "value_identity_max_window": 200,         # a value that this many samples share at one depth is no fingerprint (skipped as a block key)
    "contradiction_rel": 0.10,                # |a - b| > 10 % of the larger magnitude (and beyond the rounding of the printed values)
}

# =================================================================================================================
# text: transliteration and label keys
# =================================================================================================================
_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l",
    "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch",
    "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    # Ukrainian, Belarusian, Mongolian (Cyrillic) letters that occur in place names
    "і": "i", "ї": "yi", "є": "ye", "ґ": "g", "ў": "u", "ө": "o", "ү": "u", "қ": "k", "ғ": "g", "ң": "n", "һ": "h",
}
_LATIN_SPECIAL = str.maketrans({"ß": "ss", "æ": "ae", "ø": "o", "œ": "oe", "đ": "d", "ł": "l", "þ": "th", "ð": "d", "ı": "i",
                                "’": "", "‘": "", "'": "", "`": "", "´": "", "ʹ": "", "ʺ": "", "ʼ": ""})
# Greek letters used as site codes (alpha, beta ...) are left as they are: they are not place names


def to_ascii(s):
    """Casefolded ASCII: Cyrillic transliterated (scholarly System B style), accents and umlauts dropped, apostrophes removed.
    ASCII-only input is returned casefolded and otherwise unchanged."""
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s)).casefold()
    if s.isascii():
        return s
    out = []
    for ch in s:
        if ch in _CYR:
            out.append(_CYR[ch])
        else:
            out.append(ch)
    s = "".join(out).translate(_LATIN_SPECIAL)
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch)).encode("ascii", "ignore").decode("ascii")


GENERIC_TOKENS = frozenset((
    "core", "cores", "borehole", "bh", "hole", "drillhole", "drill", "drilling", "site", "sites", "profile", "prof", "section", "sec",
    "pit", "soil", "sample", "samples", "station", "stn", "st", "no", "nr", "num", "number", "transect", "plot", "point", "pt",
    "location", "loc", "locality", "event", "expedition", "exp", "campaign", "cruise", "sediment", "the", "of"))
# expedition / project prefixes that different sources do or do not write before the same core number
PREFIX_TOKENS = frozenset(("awi", "ps", "ark", "ru", "rus", "russia", "tdr", "tdrift", "transdrift", "lena", "kolyma", "yedoma"))
_TOK = re.compile(r"[a-z]+|[0-9]+")
_YEARISH = re.compile(r"^(19[5-9]\d|20[0-3]\d|[5-9]\d|[0-3]\d)$")

# folds applied to a transliterated Latin string to merge the common romanisation variants (kh/h/x, ts/c, yu/iu/ju ...)
_FOLD = (("shch", "s"), ("sch", "s"), ("tsch", "c"), ("zh", "z"), ("kh", "h"), ("ch", "c"), ("sh", "s"), ("ts", "c"), ("ph", "f"),
         ("yu", "u"), ("ju", "u"), ("iu", "u"), ("ya", "a"), ("ja", "a"), ("ye", "e"), ("je", "e"), ("yo", "o"), ("jo", "o"),
         ("ii", "i"), ("yi", "i"), ("iy", "i"), ("y", "i"), ("j", "i"), ("w", "v"), ("x", "h"), ("q", "k"))
_CONFUSABLE = str.maketrans({"o": "0", "l": "1", "i": "1", "s": "5", "z": "2", "b": "8", "g": "9"})


class LabelKeys:
    """All keys of one name. exact: separators, case and leading zeros ignored, Cyrillic transliterated. core: also without generic
    words. np: also without a leading expedition prefix / year token. fold: core in a romanisation-neutral spelling."""
    __slots__ = ("raw", "toks", "exact", "struct", "core", "np", "fold", "conf", "generic_shape")

    def __init__(self, text):
        a = to_ascii(text)
        # raw = the name as given, only case and spacing normalised (no transliteration): tier 0 means "written the same way"
        self.raw = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(text or "")).casefold()).strip()
        toks = []
        for t in _TOK.findall(a):
            if t.isdigit():
                t = t.lstrip("0") or "0"
            toks.append(t)
        self.toks = toks
        self.exact = "".join(toks)
        # struct keeps the boundary between two numbers ('T1-05' -> t1-5, 'T10-5' -> t10-5) that exact (and every block key) drops
        self.struct = "".join(("-" + t) if (k and t.isdigit() and toks[k - 1].isdigit()) else t for k, t in enumerate(toks))
        core = [t for t in toks if t not in GENERIC_TOKENS]
        self.core = "".join(core)
        npt = list(core)
        while npt and npt[0] in PREFIX_TOKENS and len(npt) > 1:
            npt = npt[1:]
        if len(npt) >= 3 and npt[0].isalpha() and _YEARISH.match(npt[1]) and not npt[1] == "0":
            npt = npt[2:]
        self.np = "".join(npt)
        f = self.core
        for a_, b_ in _FOLD:
            f = f.replace(a_, b_)
        f = re.sub(r"([a-z])\1+", r"\1", f)                 # double LETTERS collapse (Vilkitsky / Vilkitskii); double digits never (22 is not 2)
        self.fold = f
        self.conf = self.exact.translate(_CONFUSABLE)
        digits_only = self.exact.isdigit()
        self.generic_shape = (len(self.exact) <= 2 or not self.core
                              or (digits_only and ((len(toks) == 1 and len(self.exact) <= 4) or len(self.exact) <= 3))
                              or (self.core.isdigit() and len(self.core) <= 4 and len(toks) == 1))

    def keys(self):
        """Distinct keys usable as block / index keys (non-empty, at least 2 characters), tagged with their tier."""
        out = []
        for tier, k in ((1, self.exact), (2, self.core), (3, self.np), (3, self.fold)):
            if len(k) >= 2 and (tier, k) not in out:
                out.append((tier, k))
        return out


def osa_distance(a, b, maxd=2):
    """Optimal string alignment distance (insert, delete, substitute, adjacent transposition), early exit above maxd."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > maxd:
        return maxd + 1
    prev2, prev = None, list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        rmin = cur[0]
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            v = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                v = min(v, prev2[j - 2] + 1)
            cur[j] = v
            rmin = min(rmin, v)
        if rmin > maxd:
            return maxd + 1
        prev2, prev = prev, cur
    return prev[lb] if prev[lb] <= maxd else maxd + 1


def _typo_edit(e1, e2):
    """True for edits that are typos and not sibling markers: an adjacent transposition, or one letter inserted / dropped INSIDE the label.
    A letter replaced by another letter (F/G, B/C), a digit by a digit, or a letter added at either end (Oy7-08 / Oy7-08-F) is a sibling or a
    sub-sample, not a typo."""
    if len(e1) == len(e2):
        d = [i for i in range(len(e1)) if e1[i] != e2[i]]
        return len(d) == 2 and d[1] == d[0] + 1 and e1[d[0]] == e2[d[1]] and e1[d[1]] == e2[d[0]]
    if abs(len(e1) - len(e2)) != 1:
        return False
    a, b = (e1, e2) if len(e1) < len(e2) else (e2, e1)
    for i in range(len(b)):
        if b[:i] + b[i + 1:] == a:
            return 0 < i < len(b) - 1 and b[i].isalpha()
    return False


def _digit_only_edit(a, b):
    """True when a and b differ only in digits (a sequence number or an id, 22 against 2, 03 against 04): not a typo."""
    import difflib
    ops = [o for o in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if o[0] != "equal"]
    if not ops:
        return False
    return all((a[i1:i2] + b[j1:j2]).isdigit() for _, i1, i2, j1, j2 in ops)


def label_match(ka, kb):
    """Best agreement tier between two LabelKeys -> (tier_name, key) or None.
    0 raw equal (case and spacing only) | 1 normalised equal | 2 equal without generic words | 3 equal without expedition prefix, or
    in a romanisation-neutral spelling | 4 a typo (adjacent transposition, an inner letter dropped or added) or a letter/digit confusable (O/0, l/1) |
    5 one name's tokens are a leading or trailing part of the other's (the shorter has >= 2 tokens and a number); when the other name only
    ADDS A LEADING PART (W14103137-CR30a3 / CR30a-3) it is an alias (tier 3), when it adds a trailing part (L14-04 / L14-04B) it stays tier 5."""
    if not ka.exact or not kb.exact:
        return None
    if ka.raw == kb.raw and len(ka.raw) >= 2:
        return "0_raw_equal", ka.exact
    if ka.exact == kb.exact:
        if ka.struct == kb.struct:
            return "1_normalised_equal", ka.exact
        if ka.exact.isdigit():
            return None                                        # numeric ids cut differently (312-3-5 / 31-23-5) are different ids
        return "3_prefix_or_translit_alias", ka.exact          # the same characters, but the numbers are cut differently (T1-5 / T15)
    if ka.core and ka.core == kb.core:
        return "2_generic_words_dropped", ka.core
    if ka.np and ka.np == kb.np and len(ka.np) >= 3:
        return "3_prefix_or_translit_alias", ka.np
    if ka.fold and ka.fold == kb.fold and len(ka.fold) >= 4:
        return "3_prefix_or_translit_alias", ka.fold
    e1, e2 = ka.exact, kb.exact
    if min(len(e1), len(e2)) >= 5 and any(c.isdigit() for c in e1 + e2):
        if ka.conf == kb.conf:
            return "4_typo_or_confusable", e1
        if _typo_edit(e1, e2):
            return "4_typo_or_confusable", e1
    t1, t2 = ka.toks, kb.toks
    short, long_ = (t1, t2) if len(t1) <= len(t2) else (t2, t1)
    if len(short) >= 2 and any(t.isdigit() for t in short) and len(long_) > len(short):
        if long_[-len(short):] == short and len("".join(short)) >= 5:
            return "3_prefix_or_translit_alias", "".join(short)      # a leading part was added (a work order, a project: W14103137-CR30a3)
        if long_[:len(short)] == short or long_[-len(short):] == short:
            return "5_token_subset", "".join(short)                  # a trailing part was added (-I, B): a sub-sample or a sibling
    return None


# =================================================================================================================
# dates
# =================================================================================================================
_DATE = re.compile(r"^\s*(\d{4})(?:[-/.](\d{1,2})(?:[-/.](\d{1,2}))?)?")


def parse_date(s):
    """'1998', '1998-07', '1998-07-26', '1998-07-26T00:30:00' -> (year, month|None, day|None); None if it does not start with a year."""
    if not s:
        return None
    m = _DATE.match(str(s))
    if not m:
        return None
    y = int(m.group(1))
    if not 1800 <= y <= 2100:
        return None
    mo = int(m.group(2)) if m.group(2) else None
    d = int(m.group(3)) if m.group(3) else None
    if mo is not None and not 1 <= mo <= 12:
        mo = d = None
    if d is not None and not 1 <= d <= 31:
        d = None
    return (y, mo, d)


def date_relation(a, b):
    """-> 'day' | 'month' | 'year' | 'differ' | None (None when either date is missing). The coarser precision decides."""
    if not a or not b:
        return None
    if a[0] != b[0]:
        return "differ" if abs(a[0] - b[0]) >= 2 else "near_year"
    if a[1] is None or b[1] is None:
        return "year"
    if a[1] != b[1]:
        return "year"
    if a[2] is None or b[2] is None:
        return "month"
    return "day" if a[2] == b[2] else "month"


# =================================================================================================================
# geometry and the spatial index
# =================================================================================================================
EARTH_R = 6371000.0
M_PER_DEG = 111320.0


def haversine_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(min(1.0, math.sqrt(a)))


class _Grid:
    """Equal-width-in-metres grid on the sphere: latitude bands of cell_m, each with as many longitude cells as fit its circle."""

    def __init__(self, cell_m):
        self.cell_m = float(cell_m)
        self.dlat = self.cell_m / M_PER_DEG
        self.nband = int(math.ceil(180.0 / self.dlat))
        self.cells = defaultdict(list)
        self._nlon = {}

    def nlon(self, i):
        n = self._nlon.get(i)
        if n is None:
            lat_c = -90.0 + (i + 0.5) * self.dlat
            n = max(1, int(360.0 * M_PER_DEG * math.cos(math.radians(max(-89.9, min(89.9, lat_c)))) / self.cell_m))
            self._nlon[i] = n
        return n

    def key(self, lat, lon):
        i = min(self.nband - 1, max(0, int((lat + 90.0) / self.dlat)))
        n = self.nlon(i)
        j = int((((lon + 180.0) % 360.0) / 360.0) * n)
        return i, min(j, n - 1)

    def add(self, item, lat, lon):
        self.cells[self.key(lat, lon)].append(item)

    def near(self, lat, lon, radius_m):
        """Items in every cell that can hold a point within radius_m of (lat, lon)."""
        dl = radius_m / M_PER_DEG
        i0 = max(0, int((lat - dl + 90.0) / self.dlat))
        i1 = min(self.nband - 1, int((lat + dl + 90.0) / self.dlat))
        for i in range(i0, i1 + 1):
            n = self.nlon(i)
            lat_lo, lat_hi = -90.0 + i * self.dlat, -90.0 + (i + 1) * self.dlat
            worst = max(abs(lat_lo), abs(lat_hi), abs(lat - dl), abs(lat + dl))
            coslat = math.cos(math.radians(min(worst, 89.9)))
            half_deg = 180.0 if coslat < 1e-3 else min(180.0, radius_m / (M_PER_DEG * coslat))
            width = 360.0 / n
            if half_deg >= 180.0 or 2 * half_deg + 2 * width >= 360.0:
                js = range(n)
            else:
                j0 = int(math.floor((((lon - half_deg + 180.0) % 360.0) / width)))
                j1 = int(math.floor((((lon + half_deg + 180.0) % 360.0) / width)))
                span = (j1 - j0) % n
                js = [(j0 + k) % n for k in range(span + 1)]
            for j in js:
                c = self.cells.get((i, j))
                if c:
                    yield from c


class SpatialIndex:
    """Candidate pairs by distance, cells sized by location uncertainty.

    A feature with uncertainty u goes into the grid of the smallest level whose cell is at least 4 u wide (cell sizes 200 m, 800 m, 3.2 km,
    12.8 km, 51.2 km; larger u is not indexed). For a pair the lower-level feature queries the higher level, within zmax x (u_a + u_cap of
    the higher level) of itself, so the work per feature is a few cell lookups per level and no all-against-all comparison is made.
    Yields (i, j, d_m, combined_m) with d <= zmax x (u_i + u_j) and u_i + u_j <= max_combined_m."""
    LEVELS = (200.0, 800.0, 3200.0, 12800.0, 51200.0)

    def __init__(self, zmax=2.0, max_combined_m=20000.0):
        self.zmax, self.max_combined = zmax, max_combined_m
        self.grids = [_Grid(s) for s in self.LEVELS]
        self.items = {}                 # idx -> (lat, lon, unc, level)
        self.unindexed = 0

    def add(self, idx, lat, lon, unc):
        unc = max(float(unc or 0.0), 1.0)
        for lv, s in enumerate(self.LEVELS):
            if unc <= s / 4.0:
                self.items[idx] = (lat, lon, unc, lv)
                self.grids[lv].add(idx, lat, lon)
                return lv
        self.unindexed += 1
        return None

    def pairs(self):
        for i, (lat, lon, u, lv) in self.items.items():
            for lv2 in range(lv, len(self.LEVELS)):
                radius = self.zmax * (u + self.LEVELS[lv2] / 4.0)
                for j in self.grids[lv2].near(lat, lon, radius):
                    if j == i or (lv2 == lv and j < i):
                        continue
                    lat2, lon2, u2, _ = self.items[j]
                    rc = u + u2
                    if rc > self.max_combined:
                        continue
                    d = haversine_m(lat, lon, lat2, lon2)
                    if d <= self.zmax * rc:
                        yield i, j, d, rc


class DensityGrid:
    """Features per km2 around a point, from the counts in the 3 x 3 cells (3.2 km) around it; the floor is one feature in nine cells."""

    def __init__(self, floor_per_km2=0.011, cell_m=3200.0):
        self.g = _Grid(cell_m)
        self.cnt = defaultdict(int)
        self.floor = floor_per_km2

    def add(self, lat, lon):
        self.cnt[self.g.key(lat, lon)] += 1

    def density(self, lat, lon):
        i, j = self.g.key(lat, lon)
        n = 0
        for di in (-1, 0, 1):
            ii = i + di
            if not 0 <= ii < self.g.nband:
                continue
            nl = self.g.nlon(ii)
            for dj in (-1, 0, 1):
                n += self.cnt.get((ii, (j + dj) % nl), 0)
        area_km2 = 9.0 * (self.g.cell_m / 1000.0) ** 2
        return max(n / area_km2, self.floor)


# =================================================================================================================
# depth profiles
# =================================================================================================================
_UNIT_M = {"m": 1.0, "cm": 0.01, "mm": 0.001}
UNIT_FACTORS = (100.0, 0.01, 10.0, 0.1, 1000.0, 0.001)


def interval_m(value, top, bottom, unit):
    """(top_m, bottom_m) of a position row; a point has top == bottom; None if the unit is not a length or nothing is given."""
    k = _UNIT_M.get(unit)
    if k is None:
        return None
    if top is not None and bottom is not None:
        a, b = top * k, bottom * k
        return (a, b) if a <= b else (b, a)
    if value is not None:
        return (value * k, value * k)
    if top is not None:
        return (top * k, top * k)
    if bottom is not None:
        return (bottom * k, bottom * k)
    return None


def _tol_at(c, tol_abs, tol_rel):
    return max(tol_abs, tol_rel * abs(c))


def match_profiles(pa, pb, tol_abs=0.011, tol_rel=0.02, scale_b=1.0):
    """1:1 matching of two depth profiles. pa, pb: lists of (top_m, bottom_m, key). Returns
    {'pairs': [(ka, kb)], 'n_a', 'n_b', 'frac' (matched / min(n_a, n_b)), 'ambiguous', 'overlap_unmatched'}.
    Two intervals match when both boundaries agree within the tolerance (centres when either is a point); a point matches an interval it
    lies in (within the tolerance). The tolerance is max(tol_abs, tol_rel x depth) so 1 cm offsets of the surface convention and rounding
    differences pass but neighbouring samples of a dense profile do not."""
    A = sorted(((t, b, k) for t, b, k in pa), key=lambda r: (r[0], r[1]))
    B = sorted(((t * scale_b, b * scale_b, k) for t, b, k in pb), key=lambda r: (r[0], r[1]))
    out = {"pairs": [], "n_a": len(A), "n_b": len(B), "frac": 0.0, "ambiguous": 0, "ambiguous_pairs": set(), "overlap_unmatched": 0}
    if not A or not B:
        return out
    cb = [(t + b) / 2.0 for t, b, _ in B]
    cand = []
    maxspan = max(b - t for t, b, _ in B)
    for ia, (ta, ba, ka) in enumerate(A):
        ca = (ta + ba) / 2.0
        reach = _tol_at(max(abs(ca), abs(ba)), tol_abs, tol_rel) + maxspan / 2.0 + (ba - ta) / 2.0
        lo = bisect.bisect_left(cb, ca - reach)
        hi = bisect.bisect_right(cb, ca + reach)
        n_ok = 0
        for ib in range(lo, hi):
            tb, bb, kb = B[ib]
            tol = _tol_at(max(abs(ca), abs(cb[ib]), abs(ba), abs(bb)), tol_abs, tol_rel)
            a_pt, b_pt = ba - ta <= 1e-9, bb - tb <= 1e-9
            if a_pt and b_pt:
                cost = abs(ta - tb)
                ok = cost <= tol
            elif a_pt:
                ok = tb - tol <= ta <= bb + tol
                cost = abs(ta - cb[ib])
            elif b_pt:
                ok = ta - tol <= tb <= ba + tol
                cost = abs(tb - ca)
            else:
                cost = abs(ta - tb) + abs(ba - bb)
                ok = abs(ta - tb) <= tol and abs(ba - bb) <= tol
            if ok:
                cand.append((cost, ia, ib))
                n_ok += 1
        if n_ok > 1:
            out["ambiguous"] += 1
    cand.sort()
    used_a, used_b = set(), set()
    n_a, n_b = defaultdict(int), defaultdict(int)
    for cost, ia, ib in cand:
        n_a[ia] += 1
        n_b[ib] += 1
    for cost, ia, ib in cand:
        if ia in used_a or ib in used_b:
            continue
        used_a.add(ia)
        used_b.add(ib)
        out["pairs"].append((A[ia][2], B[ib][2]))
        if n_a[ia] > 1 or n_b[ib] > 1:                       # this partner was not the only candidate: replicates at one depth
            out["ambiguous_pairs"].add((A[ia][2], B[ib][2]))
    n = len(out["pairs"])
    out["frac"] = n / min(len(A), len(B))
    # samples of A that lie inside B's depth range yet found no partner: the profiles disagree there
    lo_b, hi_b = min(t for t, _, _ in B), max(b for _, b, _ in B)
    out["overlap_unmatched"] = sum(1 for ia, (ta, ba, _) in enumerate(A) if ia not in used_a and lo_b <= (ta + ba) / 2 <= hi_b)
    return out


def best_scale_match(pa, pb, tol_abs=0.011, tol_rel=0.02):
    """Match at scale 1, and at the usual unit-error factors (cm vs m: 100 / 0.01, mm vs cm: 10 / 0.1, mm vs m: 1000 / 0.001).
    Returns (factor, result_at_1, result_at_best) where factor is None when scale 1 is as good as any other."""
    r1 = match_profiles(pa, pb, tol_abs, tol_rel)
    best_f, best_r = None, r1
    for f in UNIT_FACTORS:
        r = match_profiles(pa, pb, tol_abs, tol_rel, scale_b=f)
        if len(r["pairs"]) > len(best_r["pairs"]) and r["frac"] >= 0.8 and len(r["pairs"]) >= 3 and r1["frac"] < 0.3:
            best_f, best_r = f, r
    return best_f, r1, best_r


def median_gap(mids):
    """Median spacing between consecutive sorted depths (m); None when fewer than two distinct depths."""
    d = sorted(mids)
    gaps = [b - a for a, b in zip(d, d[1:]) if b - a > 1e-9]
    if not gaps:
        return None
    gaps.sort()
    return gaps[len(gaps) // 2]


def replicate_fraction(profile):
    """Share of the samples of a profile [(top_m, bottom_m, key)] whose depth interval (to the millimetre) another sample of it also has.
    Split replicates give a few percent; a composite record that stacks several cores on one depth schedule gives tens of percent."""
    from collections import Counter as _C
    if len(profile) < 2:
        return 0.0
    c = _C((round(t, 3), round(b, 3)) for t, b, _ in profile)
    return sum(n - 1 for n in c.values()) / len(profile)


def spacing_irregular(depths):
    """True when the spacing of a sorted depth list is not (nearly) constant: a regular grid matches by chance, an irregular set does not.
    At least three depths (two gaps) are needed; fewer give False."""
    d = sorted(depths)
    gaps = [b - a for a, b in zip(d, d[1:]) if b - a > 1e-9]
    if len(gaps) < 2:
        return False
    mean = sum(gaps) / len(gaps)
    sd = math.sqrt(sum((g - mean) ** 2 for g in gaps) / len(gaps))
    return mean > 0 and sd / mean > 0.3


# =================================================================================================================
# values
# =================================================================================================================
def decimals_of_text(s):
    """Decimals of a printed number ('18.24' -> 2, '35' -> 0, '.5' -> 1, '5.' -> 0, '1.5e-3' -> 4: the exponent shifts the last digit)."""
    t = str(s).strip().replace(",", ".")
    m = re.match(r"^[-+]?(\d*)\.?(\d*)(?:[eE]([-+]?\d+))?$", t)
    if not m or not (m.group(1) or m.group(2)):
        return 0
    return max(0, len(m.group(2)) - int(m.group(3) or 0))


def tolerance_of_text(s):
    """Half a unit of the last printed digit: '18.24' -> 0.005, '35' -> 0.5, '.5' -> 0.05, '1.5e-3' -> 0.00005, '5.' -> 0.5."""
    t = str(s).strip().replace(",", ".")
    m = re.match(r"^[-+]?(\d*)\.?(\d*)(?:[eE]([-+]?\d+))?$", t)
    if not m or not (m.group(1) or m.group(2)):
        return 0.5
    return 0.5 * 10.0 ** (int(m.group(3) or 0) - len(m.group(2)))


def value_tolerance(dec_a, dec_b):
    """Half a unit of the last digit of the coarser value (rounding) with a tiny absolute floor."""
    return 0.5 * 10.0 ** (-min(dec_a, dec_b)) + 1e-9


class ValueIndex:
    """Empirical distribution of every variable in the database: the chance that a random sample has a value within +-tol of x."""

    def __init__(self):
        self.vals = defaultdict(list)
        self._sorted = {}

    def add(self, var, x):
        self.vals[var].append(x)

    def finish(self):
        for v, xs in self.vals.items():
            xs.sort()
            self._sorted[v] = xs

    def bits(self, var, x, tol, lo=0.2, hi=12.0):
        xs = self._sorted.get(var)
        if not xs:
            return lo
        n = len(xs)
        k = bisect.bisect_right(xs, x + tol) - bisect.bisect_left(xs, x - tol)
        p = max(k, 1) / (n + 1.0)
        return min(hi, max(lo, -math.log2(p)))


def values_identical(a, b):
    """The same number to WEIGHTS['value_identity_decimals'] decimals, and within 0.5 % for values below 0.01 (0.0009 is not 0.0000); a
    relative floor of 1e-9 absorbs the unit conversion of large values."""
    m = max(abs(a), abs(b))
    return abs(a - b) <= min(0.5 * 10.0 ** -WEIGHTS["value_identity_decimals"], 0.005 * m) + 1e-9 * m + 1e-15


def is_non_integer(x):
    """True for 0.106 or 95.7; False for 19, 19.0 or 100 (whole numbers coincide too often to identify a sample)."""
    return abs(x - round(x)) > 1e-9


_RATIO_VAR = re.compile(r"(?:^|_)ratio(?:_|$)")      # toc_tn_ratio_mass, cn_ratio_atomic ...: recomputed from rounded inputs


def compare_values(va, vb, by_column=frozenset(), rel=None):
    """Values of two samples, variable by variable. va, vb: {variable: [(x, tolerance, unit, variable_as_given, value as given, source)]}.
    A variable in by_column (one that a source of the pair gives in several columns: grain-size classes, brGDGT compounds, pH in water and in
    CaCl2) is compared column by column, only rows with the same variable_as_given; any other variable is compared whatever its column is
    called. Only the same unit is compared; within one column any agreeing pair of rows is enough (as in linkage_score.compare_meas). Ratio
    variables (C/N, TOC/TN in any form, any *_ratio* code) are left out: a ratio one source recomputed from rounded TOC and TN neither
    vetoes a pair nor counts as an identical value.
    -> {'identical': [(name, value as given)], 'agree': [name] (within rounding, not identical), 'differ': [(name, a, b)] (beyond rounding,
    by at most rel), 'contradict': [(name, a, b, fraction)] (beyond rounding and by more than rel of the larger magnitude)}."""
    rel = WEIGHTS["contradiction_rel"] if rel is None else rel
    out = {"identical": [], "agree": [], "differ": [], "contradict": []}
    for var in sorted(v for v in set(va) & set(vb) if not _RATIO_VAR.search(v)):
        if var in by_column:
            ga, gb = defaultdict(list), defaultdict(list)
            for r in va[var]:
                ga[r[3]].append(r)
            for r in vb[var]:
                gb[r[3]].append(r)
            cols = [(f"{var}[{k}]", ga[k], gb[k]) for k in sorted(set(ga) & set(gb), key=str)]
        else:
            cols = [(var, va[var], vb[var])]
        for name, ra, rb in cols:
            ident = agree = None
            best = None
            for xa, ta, ua, _, ga_, _ in ra:
                for xb, tb, ub, _, _, _ in rb:
                    if ua != ub:
                        continue
                    d = abs(xa - xb)
                    if values_identical(xa, xb):
                        ident = ga_
                    elif d <= max(ta, tb) + 1e-12 * max(1.0, abs(xa)):
                        agree = True
                    elif best is None or d < best[0]:
                        best = (d, xa, xb, max(ta, tb))
            if ident is not None:
                out["identical"].append((name, ident))
            elif agree:
                out["agree"].append(name)
            elif best is not None:
                d, xa, xb, tol = best
                frac = d / max(abs(xa), abs(xb))
                if frac > rel and d > tol:
                    out["contradict"].append((name, xa, xb, frac))
                else:
                    out["differ"].append((name, xa, xb))
    return out


def value_identity(cmp):
    """(identified, number of identical non-integer values) for a compare_values() result: >= value_identity_min_identical identical
    non-integer values, or >= value_identity_min_identical_all identical values when every shared value is identical and one is non-integer;
    never when a shared value disagrees beyond rounding."""
    n_nonint = sum(1 for _, x in cmp["identical"] if is_non_integer(x))
    if cmp["differ"] or cmp["contradict"]:
        return False, n_nonint
    if n_nonint >= WEIGHTS["value_identity_min_identical"]:
        return True, n_nonint
    return (not cmp["agree"] and len(cmp["identical"]) >= WEIGHTS["value_identity_min_identical_all"] and n_nonint >= 1), n_nonint


def same_place(lat_a, lon_a, unc_a, lat_b, lon_b, unc_b):
    """'within_0.01_deg' when both coordinates agree to value_identity_max_deg, 'within_location_radii' when the distance is inside the
    combined location uncertainty (at most spatial_max_combined_m), else None."""
    tol = WEIGHTS["value_identity_max_deg"] + 1e-9
    if abs(lat_a - lat_b) <= tol and abs((lon_b - lon_a + 180.0) % 360.0 - 180.0) <= tol:
        return "within_0.01_deg"
    if haversine_m(lat_a, lon_a, lat_b, lon_b) <= min((unc_a or 0.0) + (unc_b or 0.0), WEIGHTS["spatial_max_combined_m"]):
        return "within_location_radii"
    return None


def same_depth(da, db):
    """Depth intervals (top_m, bottom_m) whose tops and bottoms agree within value_identity_depth_tol_m (a point is top == bottom)."""
    tol = WEIGHTS["value_identity_depth_tol_m"] + 1e-6
    return abs(da[0] - db[0]) <= tol and abs(da[1] - db[1]) <= tol


# =================================================================================================================
# sources: authors, DOIs
# =================================================================================================================
_DOI = re.compile(r"10\.\d{4,9}/[^\s,;\"'<>()\[\]]+", re.I)


def extract_dois(text):
    out = []
    for m in _DOI.findall(text or ""):
        d = m.rstrip(".").lower()
        if d not in out:
            out.append(d)
    return out


def citation_authors(citation):
    """Family names (ascii, casefolded) of the authors in 'Family, Given; Family, Given (YEAR): title'; 'et al' is dropped."""
    if not citation:
        return []
    head = re.split(r"\(\s*\d{4}[a-z]?\s*\)", citation, maxsplit=1)[0]
    out = []
    for part in head.split(";"):
        fam = to_ascii(part.split(",")[0]).strip()
        fam = re.sub(r"[^a-z\- ]", "", fam).strip()
        if fam and fam not in ("et al", "al", "anonymous") and len(fam) >= 2 and fam not in out:
            out.append(fam)
    return out


def split_supplement(citation):
    """DOIs after 'In supplement to:' / 'Supplement to:' and DOIs elsewhere in a PANGAEA citation (dataset DOI first)."""
    own = extract_dois(re.split(r"In supplement to|Supplement to", citation or "", maxsplit=1)[0])
    rest = citation or ""
    m = re.search(r"(?:In supplement to|Supplement to)\s*:?(.*)", rest, re.S)
    return own, (extract_dois(m.group(1)) if m else [])


# =================================================================================================================
# union-find that refuses to merge things a source holds apart
# =================================================================================================================
class SourceConstrainedUF:
    """Union-find over features. Each component carries {source: n_features_of_the_component_in_that_source}. Two components may merge
    only if no source appears in both: a source that lists two features as separate rows has said they are different things."""

    def __init__(self, cannot=None):
        self.parent = {}
        self.src = {}
        self.members = {}
        self.cannot = cannot or {}          # x -> set of features known to be distinct from x (names differ, never linked)
        self.last_refusal = None

    def add(self, x, sources):
        if x not in self.parent:
            self.parent[x] = x
            self.src[x] = set(sources)
            self.members[x] = [x]

    def find(self, x):
        p = self.parent
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def conflict(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return None
        return self.src[ra] & self.src[rb] or None

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return True
        if self.src[ra] & self.src[rb]:
            self.last_refusal = ("source", sorted(self.src[ra] & self.src[rb]))
            return False
        if self.cannot:
            small, big = (ra, rb) if len(self.members[ra]) <= len(self.members[rb]) else (rb, ra)
            bigset = set(self.members[big])
            for m in self.members[small]:
                hit = self.cannot.get(m, set()) & bigset
                if hit:
                    self.last_refusal = ("distinct", (m, sorted(hit)[0]))
                    return False
        if len(self.members[ra]) < len(self.members[rb]):
            ra, rb = rb, ra
        self.parent[rb] = ra
        self.src[ra] |= self.src[rb]
        self.members[ra] += self.members.pop(rb)
        return True


class UnionFind:
    def __init__(self):
        self.parent = {}

    def find(self, x):
        p = self.parent
        p.setdefault(x, x)
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra

    def components(self):
        out = defaultdict(list)
        for x in list(self.parent):
            out[self.find(x)].append(x)
        return out

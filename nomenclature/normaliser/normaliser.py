"""Free-text normaliser: raw strings (English / Russian, with typos, OCR errors and abbreviations) -> vocabulary codes.

    from normaliser.normaliser import Normaliser
    n = Normaliser()
    r = n.normalise("micro-lenticular; horizontal ice band at 1938 cm up to 2 mm wide", field_hint="cryostructure")
    r.codes() -> ['CS_MLEN', ...]; r.status -> 'mapped' | 'partial' | 'unmapped' | 'empty'; r.unmapped_tokens; r.flags

Design
------
* Rules (normaliser/lexicon.py) are regexes on normalised text; every hit carries target codes, a confidence and a
  'method' (rule / code_table / fuzzy). Longest span wins; the vocabulary families returned are restricted by a
  field_hint profile (e.g. 'cryostructure' columns do not emit MAT_ material codes).
* Whole-string code tables: NRC/ASTM (Nbn, Vx, 'Frozen-Vx', 'Vr-Vs' ...), Murton & French (Le, La ...), AND2026 (mLEN,
  PWLEN, RT/CH ...), USDA texture class names.
* Layered / lenticular get AND2026 subtype letters when 'parallel/non-parallel' + 'planar/wavy/curved' precede them.
* Negation ('no ice lenses', 'IL=0') suppresses a hit and is reported in flags.
* Typos: unmatched words are compared with a key list by difflib ratio (>= 0.86) - e.g. 'reticulatd', 'lenticualr'.
  Cyrillic words are also matched after removing adjective endings.
* Anything not covered and not in IGNORE is returned in unmapped_tokens; 'massive' and 'structureless' raise flags.
"""
from __future__ import annotations

import csv
import difflib
import os
import re
import unicodedata
from dataclasses import dataclass, field

from . import lexicon as L

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

PROFILES = {
    "cryostructure": {"CS", "CTX", "HS", "ICQ", "DESC", "TIM"},
    "nrc_code": {"CS", "DESC"},
    "ice_type": {"GEN", "FORM", "TIM", "MAT", "CTX", "DESC", "ICQ", "HS", "CS"},
    "layer": {"CTX", "HS", "DESC", "GEN", "FORM", "CS"},
    "ice_content": {"ICQ", "DESC", "CS"},
    "description": {"CS", "GEN", "FORM", "TIM", "CTX", "HS", "ICQ", "DESC", "MAT"},
    None: {"CS", "GEN", "FORM", "TIM", "MAT", "CTX", "HS", "ICQ", "DESC"},
}
# in free descriptions, material codes are only emitted for these (they describe what the sample IS)
MAT_IN_DESCRIPTION = {"MAT_WATER_CRYOPEG", "MAT_WATER_PORE", "MAT_WATER_REF", "MAT_ROCK"}


def family(code):
    if code.startswith("DESC:"):
        return "DESC"
    return code.split("_", 1)[0]


def normalise_text(s):
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("–", "-").replace("—", "-").replace("−", "-").replace("­", "")
    s = s.replace("ё", "е").replace("Ё", "Е")
    s = s.lower()
    s = re.sub(r"\s+", " ", s).strip()
    return s


@dataclass
class Match:
    code: str
    confidence: float
    method: str
    span: tuple
    text: str
    note: str = ""


@dataclass
class Result:
    raw: str
    field_hint: str | None
    matches: list = field(default_factory=list)
    unmapped_tokens: list = field(default_factory=list)
    flags: list = field(default_factory=list)
    quantities: list = field(default_factory=list)
    frozen_state: str | None = None
    status: str = "unmapped"

    def codes(self, min_conf=0.0, include_desc=False):
        out = []
        for m in self.matches:
            if m.confidence < min_conf:
                continue
            if m.code.startswith("DESC:") and not include_desc:
                continue
            if m.code not in out:
                out.append(m.code)
        return out

    def best(self):
        return max(self.matches, key=lambda m: m.confidence) if self.matches else None


_RU_END = re.compile(r"(ыми|ими|ого|его|ому|ему|ая|яя|ое|ее|ой|ей|ые|ие|ую|юю|ых|их|ым|им|ом|ем|ий|ый|а|я|ы|и|у|ю|е|о)$")


def ru_stem(w):
    return _RU_END.sub("", w)


class Normaliser:
    def __init__(self, vocab_dir=os.path.join(ROOT, "vocab")):
        self.rules = []
        for p, tg, c, n in L.RULES:
            # Cyrillic compounds ('сетчато-слоистая') and layer-code compounds ('ALF-TL') may follow a hyphen
            if p.startswith(L.W) and (re.search(r"[а-я]", p) or any(t.startswith("CTX_") for t in tg)):
                p = r"(?<![а-яa-z0-9])" + p[len(L.W):]
            self.rules.append((re.compile(p), tg, c, n))
        self.known = set()
        for fn in ("material_type.csv", "ground_ice_genetic.csv", "ground_ice_form.csv", "ice_timing.csv", "cryostructure.csv",
                   "cryostrat_context.csv", "host_sediment.csv", "ice_content_quantities.csv"):
            p = os.path.join(vocab_dir, fn)
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    for r in csv.DictReader(f):
                        self.known.add(r["code"])
        # fuzzy keys: single words that identify a rule
        self.fuzzy_keys = {
            "reticulate": ["CS_RT"], "reticulated": ["CS_RT"], "lenticular": ["CS_LEN"], "layered": ["CS_LAY"], "suspended": ["CS_SUS"],
            "ataxitic": ["CS_SUS"], "crustal": ["CS_CR"], "porphyritic": ["CS_PRH"], "structureless": ["CS_NS"], "microlenticular": ["CS_MLEN"],
            "segregated": ["GEN_SEG", "MAT_ICE"], "intrasedimental": ["GEN_SEGINTR", "MAT_ICE"], "syngenetic": ["TIM_SYN"], "epigenetic": ["TIM_EPI"],
            "horizontal": [], "vertical": [], "diagonal": [], "lenses": ["CS_LEN"], "belts": ["CS_BLT"], "braided": ["CS_NWLAY"],
            "chaotic": ["CS_RTCH"], "porous": ["CS_PS"], "invisible": ["CS_NS"], "diamicton": ["HS_FAM_DIAMICTON"], "yedoma": ["CTX_U_YEDOMA"],
            "cryopeg": ["MAT_WATER_CRYOPEG", "CTX_CRYOPEG"], "permafrost": [], "transient": [], "intermediate": [],
        }
        self.ru_infix = [("микрошлиров", ["CS_MICRO"]), ("шлиров", ["CS_SEG"]), ("слоист", ["CS_LAY"]), ("сетчат", ["CS_RT"]), ("ячеист", ["CS_RT"]),
                         ("атаксит", ["CS_SUS"]), ("базальн", ["CS_SUS"]), ("корков", ["CS_CR"]), ("порфир", ["CS_PRH"]), ("линзовидн", ["CS_LEN"]),
                         ("поясков", ["CS_BLT"]), ("цементн", ["CS_NS"])]
        self.ru_keys = {}
        for p, tg, c, n in L.RULES:
            for w in re.findall(r"[а-я]{4,}", p):
                self.ru_keys.setdefault(ru_stem(w), tg)

    # ---------------------------------------------------------------------------------------------------
    def normalise(self, raw, field_hint=None) -> Result:
        res = Result(raw=raw, field_hint=field_hint)
        if raw is None or not str(raw).strip() or str(raw).strip() in ("-", "--", "?", "na", "n/a", "see above", "as above"):
            res.status = "empty"
            return res
        raw = str(raw)
        allowed = PROFILES.get(field_hint, PROFILES[None])
        if self._code_tables(raw, res, allowed):
            t = normalise_text(raw)
            self._finish(res, set(range(len(t))), t, allowed)
            return res
        text = normalise_text(raw)
        cands = []
        for rx, tg, conf, note in self.rules:
            for m in rx.finditer(text):
                if m.end() > m.start():
                    cands.append((m.start(), m.end(), tg, conf, note, m.group(0)))
        cands.sort(key=lambda c: (-(c[1] - c[0]), -c[3]))
        taken = []
        accepted = []
        for c in cands:
            if any(not (c[1] <= s or c[0] >= e) for s, e in taken):
                continue
            taken.append((c[0], c[1]))
            accepted.append(c)
        accepted.sort(key=lambda c: c[0])
        covered = set()
        for s, e, tg, conf, note, txt in accepted:
            if self._neighbour(text, s):
                res.flags.append(f"context_only:{txt}")
                covered.update(range(s, e))
                continue
            if tg == ["CS_LAY"] and re.search(r"(?:diamicton|diamict|sand|silt|peat|gravel|clay|loam|tephra|sediment)s?\s+$", text[max(0, s - 14):s]):
                res.flags.append(f"sedimentary_layer:{txt}")
                covered.update(range(s, e))
                continue
            if self._negated(text, s, e):
                res.flags.append(f"negated:{txt}")
                covered.update(range(s, e))
                continue
            covered.update(range(s, e))
            for code in self._expand(tg, txt, text, s):
                self._add(res, code, conf, "rule", (s, e), txt, note, allowed, field_hint)
        self._nrc_in_text(raw, text, covered, res, allowed, field_hint)
        self._fuzzy(text, covered, res, allowed, field_hint)
        self._material_consistency(res)
        self._finish(res, covered, text, allowed)
        return res

    def _nrc_in_text(self, raw, text, covered, res, allowed, field_hint):
        """NRC/ASTM symbols inside free text, only in their exact capitalisation (e.g. 'Ice rich zones Vx up to 20 %')."""
        for m in re.finditer(r"(?<![A-Za-z])(Nbn|Nbe|NBN|NBE|Nf|Vx|Vc|Vr|Vs|VX|VR|VS)(?![A-Za-z])", raw):
            sym = m.group(1)
            for code in L.NRC_SYMBOLS[sym]:
                self._add(res, code, L.NRC_CONF.get(sym[:1] + sym[1:].lower(), 0.6), "code_table:NRC_in_text", (m.start(), m.end()), sym,
                          "NRC/ASTM symbol in free text", allowed, field_hint)
            for mm in re.finditer(r"(?<![a-z])" + sym.lower() + r"(?![a-z])", text):
                covered.update(range(mm.start(), mm.end()))

    @staticmethod
    def _material_consistency(res):
        codes = {m.code for m in res.matches}
        drop = set()
        if "CS_RTCH" in codes:
            drop |= {"CS_RT", "CS_LEN"}
        if res.field_hint == "ice_type" and "MAT_ICE" in codes and "cryostructure" not in res.raw.lower():
            drop |= {"CS_LAY", "CS_LEN"}
        if "MAT_WATER_REF" in codes:
            drop |= {"MAT_ICE"}
        if "MAT_ICE" in codes or "MAT_WATER_REF" in codes:
            drop |= {"MAT_SED", "MAT_ORG"}
        if "MAT_REMAINS" in codes:
            drop |= {"MAT_SED"}
        res.matches = [m for m in res.matches if m.code not in drop]

    # ---------------------------------------------------------------------------------------------------
    def _code_tables(self, raw, res, allowed):
        s = raw.strip()
        # NRC / ASTM / GSC OF6041 combination codes, e.g. 'Frozen-Vx', 'Vr-Vs', 'Frozen-Vx, Nbn', 'Vr in Nbn', 'Nf'
        tokens = [t for t in re.split(r"[\s,;/]+|-(?=[A-Z])|(?<=[a-z])-|\bin\b", s) if t]
        if tokens and all(t in L.NRC_SYMBOLS or t.lower() in ("frozen", "unfrozen", "fx") for t in tokens):
            states = [t.lower() for t in tokens if t.lower() in ("frozen", "unfrozen", "fx")]
            if states:
                res.frozen_state = {"frozen": "frozen", "unfrozen": "unfrozen", "fx": "partially_frozen"}[states[0]]
            for t in tokens:
                if t in L.NRC_SYMBOLS:
                    for code in L.NRC_SYMBOLS[t]:
                        self._add(res, code, L.NRC_CONF.get(t, L.NRC_CONF.get(t[:1] + t[1:].lower(), 0.6)), "code_table:NRC", (0, len(s)), t,
                                  "NRC/ASTM symbol; see crosswalks/xw_nrc_astm.csv", allowed, None)
            if not res.matches:
                res.matches.append(Match("DESC:" + (res.frozen_state or "frozen"), 0.6, "code_table:NRC", (0, len(s)), s))
            if len([t for t in tokens if t in L.NRC_SYMBOLS]) > 1:
                res.flags.append("nrc_combination: several symbols in one interval; OF6041 does not define the combination semantics")
            return True
        if tokens and all(t in L.AND2026_CODES for t in tokens):
            for t in tokens:
                self._add(res, L.AND2026_CODES[t], 0.95, "code_table:AND2026", (0, len(s)), t, "", allowed, None)
            return True
        toks2 = [t for t in re.split(r"[\s,;]+", s) if t]
        if toks2 and all(t in L.MF_CODES for t in toks2) and any(len(t) == 2 for t in toks2):
            for t in toks2:
                for code in L.MF_CODES[t]:
                    self._add(res, code, 0.85, "code_table:MF1994", (0, len(s)), t, "Murton & French 1994 code", allowed, None)
            return True
        return False

    def _expand(self, targets, txt, text, start):
        out = []
        for code in targets:
            if code == "HS_TEXCLASS":
                out.append(L.USDA_CLASS.get(re.sub(r"\s+", " ", txt), "HS_FAM_LOAM"))
                continue
            if code in ("CS_LAY", "CS_LEN"):
                pre = text[max(0, start - 40):start]
                s1 = "N" if re.search(r"non-?parallel\W*(?:\w+\W+){0,2}$", pre) else ("P" if re.search(r"parallel\W*(?:\w+\W+){0,2}$", pre) else "")
                s2 = ""
                for word, letter in (("planar", "P"), ("wavy", "W"), ("curved", "C")):
                    if re.search(word + r"\W*(?:\w+\W+){0,1}$", pre):
                        s2 = letter
                if s1 and s2:
                    out.append(f"CS_{s1}{s2}{code[3:]}")
                    continue
            out.append(code)
        return out

    @staticmethod
    def _neighbour(text, s):
        """True if the hit names a neighbouring body, not the sample (e.g. 'Ice soil overlying massive ice')."""
        return bool(re.search(r"(?:overlying|underlying|overlain by|underlain by|toward|towards|next to|near|adjacent to|contact with)\s+(?:the\s+|an?\s+)?$",
                              text[max(0, s - 22):s]))

    def _negated(self, text, s, e):
        before = text[max(0, s - 12):s]
        after = text[e:e + 3]
        if re.search(r"(?:^|\W)(?:no|without|not|lack of|absence of|нет|без)\s+$", before):
            return True
        if re.match(r"\s*=\s*0", after):
            return True
        return False

    def _add(self, res, code, conf, method, span, txt, note, allowed, field_hint):
        fam = family(code)
        if fam not in allowed:
            return
        if fam == "MAT" and field_hint == "description" and code not in MAT_IN_DESCRIPTION:
            return
        if not code.startswith("DESC:") and self.known and code not in self.known:
            res.flags.append(f"unknown_code:{code}")
            return
        for m in res.matches:
            if m.code == code:
                m.confidence = max(m.confidence, conf)
                return
        res.matches.append(Match(code, round(conf, 3), method, span, txt, note))
        if code == "CS_NS" and "massive" in txt:
            res.flags.append("massive_ambiguous: 'massive' read as pore-ice cryotexture (Russian usage); check if massive ICE was meant")
        if code == "CS_NS" and "structureless" in txt:
            res.flags.append("structureless_visibility_unknown")

    def _fuzzy(self, text, covered, res, allowed, field_hint):
        for m in re.finditer(r"[a-zа-я][a-zа-я\-]{4,}", text):
            if any(i in covered for i in range(m.start(), m.end())):
                continue
            w = m.group(0)
            if w in L.IGNORE:
                continue
            if re.match(r"[а-я]", w):
                hit = False
                for part in w.split("-"):
                    for stem, codes in self.ru_infix:
                        if stem in part:
                            for code in codes:
                                self._add(res, code, 0.8, "ru_infix", (m.start(), m.end()), w, f"contains '{stem}'", allowed, field_hint)
                            hit = True
                            break
                if hit:
                    covered.update(range(m.start(), m.end()))
                    continue
                st = ru_stem(w)
                best = difflib.get_close_matches(st, list(self.ru_keys), n=1, cutoff=0.84)
                if best:
                    for code in self.ru_keys[best[0]]:
                        if code != "HS_TEXCLASS":
                            self._add(res, code, 0.6, "fuzzy:ru", (m.start(), m.end()), w, f"~{best[0]}", allowed, field_hint)
                    covered.update(range(m.start(), m.end()))
                continue
            if len(w) < 6:
                continue
            best = difflib.get_close_matches(w, list(self.fuzzy_keys), n=1, cutoff=0.86)
            if best and best[0] != w:
                for code in self.fuzzy_keys[best[0]]:
                    self._add(res, code, 0.65, "fuzzy", (m.start(), m.end()), w, f"~{best[0]}", allowed, field_hint)
                covered.update(range(m.start(), m.end()))
                res.flags.append(f"fuzzy:{w}->{best[0]}")
            elif best:
                covered.update(range(m.start(), m.end()))

    def _finish(self, res, covered, text, allowed):
        for m in re.finditer(r"(\d+(?:[.,]\d+)?)(?:\s*(?:-|to|–)\s*(\d+(?:[.,]\d+)?))?\s*(mm|cm|m|%|vol%|wt%)(?![a-z])", text):
            res.quantities.append(dict(low=m.group(1).replace(",", "."), high=(m.group(2) or "").replace(",", "."), unit=m.group(3), at=m.start()))
        if covered is not None:
            for m in re.finditer(r"[^\W\d_][\w\-'\.]*", text):
                if any(i in covered for i in range(m.start(), m.end())):
                    continue
                w = m.group(0).strip(".-'")
                if not w or w in L.IGNORE or len(w) <= 2:
                    continue
                res.unmapped_tokens.append(w)
        real = [m for m in res.matches if not m.code.startswith("DESC:")]
        if real:
            res.status = "partial" if res.unmapped_tokens else "mapped"
        elif res.matches:
            res.status = "descriptor_only"
        else:
            res.status = "unmapped"

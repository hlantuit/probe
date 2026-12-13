"""Shared helpers of the Russian grey-literature pipeline (standard library only, runs on the laptop and on Albedo).

Used by hpc/ru_inventory.py (inventory + keyword prefilter), hpc/screen_ru_abstracts.py (LLM screening of
title + abstract), hpc/fetch_ru.py (open full texts) and hpc/ocr_ru.py (scans). Self test:
    python hpc/ru_common.py --selftest

Contents
  - text normalisation (fold: lower case, e for yo, no soft hyphens), titles/author keys for de-duplication
  - the SHARED paper key of the project brief (same transliteration as harvest_literature/scripts/build_inventory.py)
  - the Russian (and a few English) stems of the relevance prefilter, in tiers, with the NAME of every stem that hit
  - small helpers: ids, JSONL/CSV readers that survive a half-written last line
Past lesson built into the stems: a filter on the oblique stem 'льд' alone missed the nominative 'лед'
('Подземный лед ...'); both stems are listed, and 'ё' is folded to 'е' first.
"""
from __future__ import annotations

import csv
import hashlib
import html
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(os.environ.get("PSDB") or Path(__file__).resolve().parents[1])
GREY = ROOT / "harvest_grey_ru"

ACCESS = ("open PDF", "autoreferat only", "paywalled", "unknown")      # the four values of the inventory column
ACCESS_RANK = {"open PDF": 3, "autoreferat only": 2, "paywalled": 1, "unknown": 0}
DOC_TYPES = ("dissertation", "autoreferat", "article", "monograph", "report")

csv.field_size_limit(10 ** 9)


# --------------------------------------------------------------------------------------------- readers
def read_jsonl(path):
    """Yield the records of a JSONL file; a half-written or damaged line is skipped (counted in read_jsonl.skipped)."""
    read_jsonl.skipped = 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                read_jsonl.skipped += 1


read_jsonl.skipped = 0


def read_csv(path):
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return list(csv.DictReader(f))


# ------------------------------------------------------------------------------------ text normalisation
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def clean_html(s):
    """Strip tags (CyberLeninka marks the query words with <b>), unescape entities, collapse white space."""
    s = html.unescape(_TAG.sub("", str(s or "")))
    return _WS.sub(" ", s.replace("­", "")).strip()


def fold(s):
    """Lower case, yo -> ye, NFKC, soft hyphens removed. All stems are matched on folded text."""
    s = unicodedata.normalize("NFKC", str(s or "")).replace("­", "")
    return s.lower().replace("ё", "е")


def compact(s):
    """Letters and digits only (Latin + Cyrillic), folded: 'повторно - жильных' == 'повторно-жильных'."""
    return re.sub(r"[^0-9a-zа-я]+", "", fold(s))


def title_key(title, n=70):
    return compact(title)[:n]


def sanitize_id(s, maxlen=60):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(s)).strip("_.")[:maxlen]


def short_hash(s, n=12):
    return hashlib.sha1(str(s).encode("utf-8")).hexdigest()[:n]


# ------------------------------------------------------------------------------------------------ names
def split_authors(s):
    """'A; B' or 'Иванов И.И., Петров П.П.' (surname + initials, comma separated) -> list. A comma inside one
    'Фамилия, Имя Отчество' is NOT a separator."""
    s = str(s or "").strip()
    if not s:
        return []
    s = re.sub(r"\bи\s+др\.?", "", s)
    if ";" in s:
        parts = s.split(";")
    else:
        parts = re.split(r",\s*(?=[А-ЯЁA-Z][а-яёa-z\-]+\s+[А-ЯЁA-Z]\.)", s)
    out = []
    for p in parts:
        p = p.strip(" ,;")
        if p.endswith(".") and not re.search(r"[А-ЯЁA-Z]\.$", p):      # keep the period of an initial ('Л.С.')
            p = p[:-1]
        if p:
            out.append(p)
    return out


def norm_author(a):
    """'Васильчук, Алла Константиновна' -> 'Васильчук Алла Константиновна' (surname first, as the sources print it)."""
    s = _WS.sub(" ", str(a or "").replace(",", " ")).strip(" ")
    return s[:-1] if s.endswith(".") and not re.search(r"[А-ЯЁA-Z]\.$", s) else s


def surname_of(author):
    toks = norm_author(author).split()
    return toks[0] if toks else ""


def same_surname(a, b):
    """True when one of the two is unknown, or the compact surnames share a 4-letter prefix (Чижов-ой / Чижов-а)."""
    a, b = compact(a), compact(b)
    if not a or not b:
        return True
    k = min(4, len(a), len(b))
    return a[:k] == b[:k]


# -------------------------------------------------------------------- the SHARED paper key (the project brief)
# Identical to harvest_literature/scripts/build_inventory.py: Cyrillic is transliterated BEFORE ascii folding.
CYR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
               ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u",
                "f", "kh", "ts", "ch", "sh", "shch", "", "y", "", "e", "yu", "ya"]))


def translit(s):
    out = []
    for ch in s or "":
        lo = ch.lower()
        if lo in CYR:
            t = CYR[lo]
            out.append(t.capitalize() if ch != lo and t else t)
        else:
            out.append(ch)
    return "".join(out)


def ascii_fold(s):
    return unicodedata.normalize("NFKD", translit(s or "")).encode("ascii", "ignore").decode("ascii")


def norm_title60(t):
    t = ascii_fold(str(t or "")).lower()
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:60]


def paper_key(first_author_surname, year, title):
    """No DOI in this corpus: surname|year|title60, with the surname taken from the FIRST token (these sources print
    the surname first). Compatible with the literature inventory's key for the same work when it is stored the same way."""
    sn = re.sub(r"[^a-z\-' ]", "", ascii_fold(first_author_surname or "").lower()).strip()
    return f"{sn}|{str(year or '').strip()[:4]}|{norm_title60(title)}"


# ------------------------------------------------------------------------------------ relevance stems
# All patterns run on fold()ed text (lower case, 'е' for 'ё'). Names are what the authors sees in the 'prefilter_hits' column.
# TIER 1 = permafrost-specific: one hit in title OR abstract passes ('strong').
T1_RU = [
    ("мерзл", r"мерзл"),                                  # мерзлый, многолетнемерзлый, вечномерзлый, мерзлота, мерзлотный
    ("криолит", r"криолит"),                              # криолитозона, криолитология, криолитогенез
    ("геокриол", r"геокриол"),
    ("криолог", r"криолог"),                              # 'Гляциология и криология Земли' (specialty 25.00.31 / 1.6.8)
    ("криоген", r"криоген"),                              # криогенный, криогенез, криогенн-
    ("криопэг", r"криопэг|криопег"),
    ("крио-прочее", r"криотурб|криозем|криосол|криопедол|криострат|криоструктур|криотекстур|криофаци|криомор|"
                    r"криогидр|криосед|криокласт|криосфер"),
    ("термокарст", r"термокарст"),
    ("термоабразия", r"термоабраз|термоэроз|термоденуд"),
    ("едома", r"\bедом"),
    ("ледовый комплекс", r"ледов\w*\s+комплекс"),
    ("повторно-жильн", r"повторно[\s-]*жильн|полигонально[\s-]*жильн|жильн\w*\s+(?:лед|льд)|ледян\w*\s+жил|"
                       r"клиновидн\w*\s+(?:лед|льд|жил)"),
    ("подземный лед", r"подземн\w*\s+(?:лед|льд)|внутригрунтов\w*\s+(?:лед|льд)|пластов\w*\s+(?:лед|льд|залеж)|"
                      r"погребенн\w*\s+(?:лед|льд)"),
    ("льдистость", r"льдист|льдосодерж|льдонасыщ|льдовыдел|ледогрунт|ледонасыщ|льдоемк|ледовитост"),
    ("сегрегац", r"сегрегацион|шлировид|\bшлир"),
    ("бугры пучения", r"булгунн|\bпинго|бугр\w*\s+пучен|гидролаккол|многолетнебугрист|бугрист\w*\s+торф|"
                      r"торфян\w*\s+бугр|\bбугор\s+пучен"),
    ("морозобой", r"морозобой"),
    ("талик", r"\bталик|талых\s+зон"),
    ("деятельный слой", r"деятельн\w*\s+сло"),
    ("сезонноталый", r"сезонн\w*[\s-]*(?:тал|оттаив|протаив|промерз|мерзл)|сезоннотал|сезоннопротаив|сезонномерз"),
    ("над/подмерзлотн", r"(?:над|меж|под|внутри)мерзлот"),
]
# TIER 2, three groups. weak = no tier-1 hit but at least two distinct tier-2 hits (any groups) in title + abstract.
ICE_RU = [("лед", r"\bлед\b|\bлед(?:ов|ян)\w*|\bльд\w*|подледн")]       # nominative 'лед' AND the oblique stem 'льд'
SAMPLE_RU = [
    ("засолен", r"засолен|солевой\s+состав|минерализац"),
    ("керн", r"\bкерн"),
    ("скважин", r"скважин"),
    ("разрез", r"\bразрез|обнажени|\bшурф"),
    ("образец", r"\bобразц|\bпроб(?:а|ы|у|е|ой|ам|ами|ах|ы)\b|\bпробоотбор"),
    ("отложени", r"отложени|осадочн|\bосадк"),
    ("грунт", r"\bгрунт|\bпород[аыуе]?\b|\bпородах"),
    ("торф", r"\bторф"),
    ("почв", r"\bпочв|\bпочвен"),
    ("органика", r"органическ\w*\s+(?:вещест|углерод)|\bуглерод|\bтоц\b"),
    ("изотоп", r"изотоп|\bд18|δ18|\b18o\b|дейтери"),
    ("радиоуглерод", r"радиоуглерод|\b14c\b|геохронолог|датирован|\bвозраст\w*\s+(?:отложен|пород)"),
    ("гранулометр", r"гранулометр|механическ\w*\s+состав|зернов\w*\s+состав"),
    ("влажность", r"влажност|влагосодерж|\bплотност|пористост"),
    ("палинолог", r"пыльц|палинолог|споров|спорово"),
    ("газ", r"\bметан|парников\w*\s+газ|газов\w*\s+включен|\bгаз\w*\s+состав"),
    ("гидрохим", r"гидрохим|гидрогеохим|химическ\w*\s+состав|подземн\w*\s+вод"),
    ("микробиол", r"микроорганизм|микроб|бактери|\bднк\b|археи"),
    ("загрязнение", r"\bртут|тяжел\w*\s+металл|нефтепродукт|загрязнен"),
    ("свойства", r"физико-?механическ|теплофизическ|теплопроводн|прочностн\w*\s+свойств"),
    ("подземн", r"подземн"),
    ("жильн", r"жильн"),
    ("квартер", r"голоцен|плейстоцен|четвертичн|палеогеограф|палеоклимат|палеоэколог"),
    ("наледь", r"налед"),
]
# one hit of these alone is enough for 'weak': they name sample-level work (dates, pollen, grain size, salinity, peat)
SINGLE_PASS = {"радиоуглерод", "палинолог", "гранулометр", "засолен", "торф"}
REGION_RU = [
    ("арктика", r"арктик|арктическ|субарктик|субарктическ|заполяр|приполяр|полярн"),
    ("тундра", r"тундр"),
    ("ямал", r"\bямал|гыдан|тазовск|пур-?тазов|надым"),
    ("таймыр", r"таймыр|норильск|\bтикси\b|лаптев"),
    ("якутия", r"\bякут|\bсаха\b|\bсаха\s|оймякон|верхоянск|алданск|вилюй|\bлен[аыеуой]\b|индигирк|\bколым|яно-индигир"),
    ("чукотка", r"чукот|магадан|камчатк|анадыр|аляск|\bберинг"),
    ("европейский север", r"ненецк|больше?земельск|\bпечор|воркут|\bпайхой|новая\s+земля|новой\s+земли|вайгач|\bкарск\w*\s+мор|баренц"),
    ("сибирь", r"сибир|забайкал|\bбайкал|красноярск\w*\s+кра"),
    ("шельф", r"\bшельф|прибрежн\w*\s+зон|\bберегов"),
]
# English: the DTIC translations of Soviet permafrost papers and other English records in archive.org
T1_EN = [
    ("permafrost", r"permafrost|perennially\s+frozen|frozen\s+(?:ground|soil|earth|rock|sediment|deposit)|ground[\s-]ice"),
    ("ice wedge", r"ice[\s-]wedge|massive\s+ice|ice\s+complex|yedoma|edoma|segregat\w*\s+ice|thermokarst|talik"),
    ("cryo", r"cryo(?:genic|lithol|strat|turb|sol)|active\s+layer|periglacial|\bpingo|geocryol|\bmerzlot"),
]
T2_EN = [
    ("sample", r"\bboreholes?\b|\bdrill\w*|\bcores?\b|\bsamples?\b|\bsection\b|\bexposure"),
    ("region", r"siberia|yakut|arctic|alaska|tundra|kolyma|\blena\b|yamal|taymyr|chukot|north\s+(?:russia|soviet)|ussr|soviet"),
    ("ground", r"\bsoils?\b|sediment|deposits?\b|\bice\b|moisture|density|salin|isotop|carbon"),
]

_c = lambda lst: [(n, re.compile(rx)) for n, rx in lst]
T1_C, ICE_C, SAMPLE_C, REGION_C = _c(T1_RU + T1_EN), _c(ICE_RU), _c(SAMPLE_RU), _c(REGION_RU)
T2EN_C = _c(T2_EN)
# routes that are permafrost evidence by themselves (the specialty catalogue the record was listed under)
ROUTE_STRONG = re.compile(r"25\.00\.31|11\.00\.13|1\.6\.8\b|гляциолог\w*\s+и\s+криолог")   # NOT 'мерзлотоведение' alone: 25.00.08 is all engineering geology


def _hits(compiled, text):
    return [n for n, rx in compiled if rx.search(text)]


def prefilter(title, abstract="", route=""):
    """-> (tier, hits). tier: 'strong' | 'weak' | 'none'. hits: 't:<stem>' for a title hit, 'a:<stem>' for abstract only.
    strong = a permafrost-specific stem in the TITLE, or two different ones in the abstract / snippets;
    weak   = one permafrost-specific stem in the abstract only (RSL snippets are quotes of the query words, many are
             incidental), or a permafrost specialty route only (25.00.31 also holds glaciers and avalanches), or no such stem
             but at least two distinct context stems (ice, sample words, region words) in title + abstract, or one stem
             of SINGLE_PASS (radiocarbon, pollen, grain size, salinity, peat);
    none   = the rest (not sent to the LLM; a random sample is printed by the inventory job so a human can audit it).
    Both 'strong' and 'weak' are screened by the LLM, which is the actual judge; the tiers only say how good the evidence is."""
    ft, fa = fold(title), fold(abstract)
    t1_t = _hits(T1_C, ft)
    t1_a = [n for n in _hits(T1_C, fa) if n not in t1_t]
    hits = [f"t:{n}" for n in t1_t] + [f"a:{n}" for n in t1_a]
    route_hit = bool(route and ROUTE_STRONG.search(fold(route)))
    if route_hit:
        hits.append("route")
    if t1_t or len(t1_a) >= 2:
        return "strong", hits[:10]
    if hits:
        return "weak", hits[:10]
    both = ft + " \n " + fa
    ctx = _hits(ICE_C, both) + _hits(SAMPLE_C, both) + _hits(REGION_C, both) + _hits(T2EN_C, both)
    ctx = list(dict.fromkeys(ctx))
    if len(ctx) >= 2 or SINGLE_PASS & set(ctx):
        return "weak", [f"c:{n}" for n in ctx[:10]]
    return "none", [f"c:{n}" for n in ctx]


# ------------------------------------------------------------------------------------------------ self test
def selftest():
    must_pass_strong = [
        "Подземный лед Центральной Якутии", "Лёд и мерзлота", "Повторно-жильные льды Колымской низменности",
        "Ледовый комплекс Яно-Индигирской низменности", "Криолитозона Западной Сибири", "Едома Колымской низменности",
        "Закономерности распространения метана в многолетнемерзлых породах", "Булгунняхи и пинго",
        "Термокарстовые озера", "Деятельный слой на Ямале", "Засоленные мерзлые породы", "Криопэги Арктики",
        "Вечная мерзлота в Северном крае", "Permafrost and ground ice in Siberia", "Исследование криогенных текстур",
    ]
    must_pass_weak = ["Лед в разрезах Ямала", "Отложения и керн скважин на шельфе Лаптевых", "Лёд на Таймыре",
                      "Динамика температурных колебаний поверхностного почвенного покрова в арктическом регионе",
                      "Радиоуглеродные даты лаборатории ВСЕГЕИ (ЛГ). Список III"]
    must_fail = [
        "Продуктивность и качество люцерны серповидной в зависимости от применения азотфиксирующих препаратов в условиях Центральной Якутии",
        "Теоретические основы бухгалтерского учета", "Моделирование нагонов в Белом и Баренцовом морях",
        "Коррекция копинг-стратегий у студентов в процессе психологического консультирования",   # 'копинго' must not hit 'пинго'
    ]
    bad = []
    for t in must_pass_strong:
        if prefilter(t)[0] != "strong":
            bad.append(("strong", t, prefilter(t)))
    for t in must_pass_weak:
        if prefilter(t)[0] not in ("strong", "weak"):
            bad.append(("weak", t, prefilter(t)))
    for t in must_fail:
        if prefilter(t)[0] != "none":
            bad.append(("none", t, prefilter(t)))
    # nominative vs oblique: the lesson of the earlier filter
    for t in ("лед", "льда", "льдов", "льду", "ледяной", "ледовый"):
        if not ICE_C[0][1].search(fold(t)):
            bad.append(("ice", t, None))
    # shared key: same work printed in two orders of words and with a hyphen variant
    k1 = title_key("Формирование повторно - жильных льдов и бугров пучения в голоцене")
    k2 = title_key("Формирование повторно-жильных льдов и бугров пучения в голоцене : На примере тундры")
    if k1[:50] != k2[:50]:
        bad.append(("key", k1, k2))
    if paper_key("Васильчук", 2009, "Палинология и хронология повторно-жильных льдов") != \
            "vasilchuk|2009|palinologiya i khronologiya povtorno zhilnykh ldov":
        bad.append(("paper_key", paper_key("Васильчук", 2009, "Палинология и хронология повторно-жильных льдов"), ""))
    if not same_surname("Чижовой", "Чижова"):
        bad.append(("surname", "Чижовой/Чижова", ""))
    if split_authors("Милевский Л.С., Богачев С.С., Мироненко А.П.") != ["Милевский Л.С.", "Богачев С.С.", "Мироненко А.П."]:
        bad.append(("authors", "initials list", split_authors("Милевский Л.С., Богачев С.С., Мироненко А.П.")))
    if split_authors("Кондаков, Владимир Васильевич") != ["Кондаков, Владимир Васильевич"]:
        bad.append(("authors", "single comma name", ""))
    print("selftest:", "OK" if not bad else f"{len(bad)} FAILED")
    for b in bad:
        print("  FAIL", b)
    return not bad


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if selftest() else 1)
    print(__doc__)

"""Tests for the free-text normaliser on real strings (all copied from opened sources; see raw_strings/test_corpus.csv)."""
import csv
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from normaliser.normaliser import Normaliser  # noqa: E402
from normaliser import evaluate  # noqa: E402


@pytest.fixture(scope="module")
def n():
    return Normaliser()


CASES = [  # raw string (source), field_hint, expected codes (subset that must be present), codes that must be absent
    ("micro-lenticular; horizontal ice band at 1938 cm up to 2 mm wide", "cryostructure", {"CS_MLEN"}, set()),   # PANGAEA.914874/6
    ("structureless non-visible", "cryostructure", {"CS_PS"}, {"CS_ST"}),                                       # AWI usage
    ("lens-like reticulated, banded", "cryostructure", {"CS_RT"}, set()),                                       # PANGAEA.884071 family
    ("Massive", "cryostructure", {"CS_NS"}, {"CS_MA"}),                                                         # Russian-style massive
    ("Massive ice (MI)", "ice_type", {"CS_MA", "FORM_MASSIVE", "MAT_ICE"}, {"CS_NS"}),
    ("Late Pleistocene segregated-intrusive ice", "ice_type", {"GEN_SEGINTR", "MAT_ICE"}, set()),
    ("Holocene ice wedges (hIW)", "ice_type", {"GEN_WEDGE", "FORM_WEDGE"}, set()),
    ("Non-massive intrasedimental ice", "ice_type", {"GEN_SEGINTR"}, {"CS_MA"}),
    ("Basal glacier ice", "ice_type", {"GEN_BUR_GLAC_BAS"}, {"CS_SUS"}),
    ("атакситовая", "cryostructure", {"CS_SUS"}, set()),
    ("атаксйтовая", "cryostructure", {"CS_SUS"}, set()),          # OCR misspelling (Vtyurina 1974)
    ("частослоистая", "cryostructure", {"CS_LAY"}, set()),
    ("сетчато-слоистой", "cryostructure", {"CS_RT", "CS_LAY"}, set()),
    ("Корковая", "cryostructure", {"CS_CR"}, set()),                # GOST R 58325 Table G.1
    ("IL-PD s+p", "layer", {"CTX_IL", "HS_FAM_ORGMIN"}, set()),     # Kanevskiy ADC
    ("ALF-TL s+p", "layer", {"CTX_AL_F", "CTX_TL"}, set()),
    ("non-parallel wavy lenticular", "cryostructure", {"CS_NWLEN"}, {"CS_LEN"}),
    ("Le, La", "cryostructure", {"CS_LEN", "CS_LAY"}, set()),       # Murton & French codes
    ("PWLEN", "cryostructure", {"CS_PWLEN"}, set()),                # AND2026 code
    ("Silt with latent micro-lenticular cryostructure", "description", {"HS_FAM_SILT", "CS_LATMLEN"}, {"CS_MLEN"}),
    ("Ice soil overlying massive ice", "ice_type", {"FORM_ICE_SOIL"}, {"FORM_MASSIVE"}),
    ("Snow pack ice", "ice_type", {"MAT_WATER_REF"}, {"MAT_ICE"}),
    ("no IL above the ice wedge", "description", {"GEN_WEDGE"}, {"CTX_IL"}),
]


@pytest.mark.parametrize("raw,hint,must,must_not", CASES)
def test_cases(n, raw, hint, must, must_not):
    r = n.normalise(raw, hint)
    got = set(r.codes(min_conf=0.6))
    assert must <= got, (raw, got)
    assert not (must_not & got), (raw, got)


@pytest.mark.parametrize("raw,state,codes", [
    ("Frozen-Vx", "frozen", {"CS_PRH"}), ("Vr-Vs", None, {"CS_RT", "CS_SEG"}), ("Nbn", None, {"CS_PS"}),
    ("Frozen-Nbn", "frozen", {"CS_PS"}), ("Frozen-Vx, Nbn", "frozen", {"CS_PRH", "CS_PS"}), ("Unfrozen", "unfrozen", set()),
])
def test_gsc_of6041_codes(n, raw, state, codes):
    r = n.normalise(raw, "nrc_code")
    assert r.frozen_state == state
    assert set(r.codes()) == codes


def test_flags_and_unmapped(n):
    r = n.normalise("Massive", "cryostructure")
    assert any(f.startswith("massive_ambiguous") for f in r.flags)
    r = n.normalise("polozatik", "cryostructure")
    assert r.status == "unmapped" and r.unmapped_tokens == ["polozatik"]
    assert n.normalise("-", "cryostructure").status == "empty"


def test_every_emitted_code_exists(n):
    rows = evaluate.load_corpus()
    bad = set()
    for r in rows:
        res = n.normalise(r["raw"], r["field_hint"])
        bad |= {f for f in res.flags if f.startswith("unknown_code")}
    assert not bad, bad


def test_gold_scores_regression():
    cov, gs = evaluate.run()
    assert gs["dev"]["precision"] >= 0.9 and gs["dev"]["recall"] >= 0.9
    assert gs["heldout"]["precision"] >= 0.75 and gs["heldout"]["recall"] >= 0.8

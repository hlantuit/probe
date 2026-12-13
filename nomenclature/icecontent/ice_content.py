"""Ice-content quantities and conversions for the permafrost sample database (vocabulary V5).

Conventions used in this module
-------------------------------
* All contents are FRACTIONS (0.85, not 85 %). Gravimetric contents can exceed 1 (Harris et al. 1988, 'ice content').
* Densities in g/cm3 (= Mg/m3); masses in g; volumes in cm3.
* "GIC_dry" (gravimetric ice/water content, dry-mass basis) = m_ice / m_dry_solids.
  "GIC_wet" (wet-mass basis; AWI 'absolute ice content') = m_ice / m_total (frozen, wet).
  When ice is the only water phase measured (oven-drying of a frozen sample), ice content = total water content
  (Harris et al. 1988 'water content, total': unfrozen water + ice); this module calls both 'GIC'.
* "VIC" (volumetric ice content) = V_ice / V_total of the frozen sample (cannot exceed 1).
* "EIC" (excess-ice content, volumetric) = volume of ice exceeding the pore volume the ground would have when
  unfrozen (Harris et al. 1988, 'ice, excess'), divided by the frozen sample volume.
* "Visible ice" = field estimate of visible (segregated + massive) ice volume % (Andersen et al. 2026, 5.3);
  it EXCLUDES pore ice, so it is not a VIC.

Ice density: physical value ~0.917 g/cm3 (French & Shur 2010 give a 9.05 % volume expansion on freezing,
1/1.0905 = 0.917). Several Shur-school and compilation sources use the rounded convention 0.9 g/cm3
(Karjalainen et al. 2022 Eqs 1-2; Kanevskiy et al. Arctic Data Center files; Shur et al. 2010 AKDOT report p. 13),
and the factor 1.09 (= 1/0.917) appears as 'water content x 1.09' (Shur & Jorgenson 1998 p. 994) and in
e = 1.09 w Gs (Stephani et al. 2010 Eq. 3). Every function takes the density as a parameter: never mix conventions
silently. Derived values must be stored with their inputs and method code (see DerivedValue / derive_vic).

Project convention (authors' decision 2026-10-06): every value WE derive uses RHO_ICE_PROJECT = 0.917, the default of
every function here. RHO_ICE_CONVENTION = 0.9 is passed explicitly only to reproduce a source that used it.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

RHO_WATER = 1.0                 # g/cm3, conventional
RHO_ICE_PHYSICAL = 0.917        # g/cm3, pure ice near 0 C (1/1.0905, FS2010 9.05 % expansion)
RHO_ICE_CONVENTION = 0.9        # g/cm3, rounded value used by KAR2022, ADC (Kanevskiy) files, SHUR2010
RHO_ICE_PROJECT = RHO_ICE_PHYSICAL  # g/cm3, the project's convention for derived values (authors' decision 2026-10-06)
WATER_TO_ICE_VOLUME_FACTOR = 1.09  # SJ1998 'water content x 1.09'; STE2010 Eq. 3

# Karjalainen et al. (2022) specific gravities per soil-material class (section 2.2.2)
KARJALAINEN_GS = {"M": 2.5, "MP": 2.0, "P": 1.5}
GS_DEFAULT_MINERAL = 2.65       # STE2010 'Gs (2.65 assumed if not measured for sample)'


def _check_nonneg(**kw):
    for k, v in kw.items():
        if v is None:
            raise ValueError(f"{k} is required")
        if v < 0:
            raise ValueError(f"{k} must be >= 0 (got {v})")


# ---------------------------------------------------------------------------------------------------------------
# Gravimetric contents
def gic_dry_from_masses(m_frozen_total: float, m_dry: float) -> float:
    """Gravimetric ice (total water) content, DRY basis = (m_total - m_dry) / m_dry.

    Harris et al. (1988) 'ice content' / 'water content, total' (dry-weight basis, can exceed 100 %).
    Arctic Data Center (Kanevskiy) files: GMC = mass of water / dry soil mass, oven-drying 90 C, 72 h.
    """
    _check_nonneg(m_frozen_total=m_frozen_total, m_dry=m_dry)
    if m_dry == 0:
        raise ValueError("m_dry must be > 0")
    if m_frozen_total < m_dry:
        raise ValueError("total mass smaller than dry mass")
    return (m_frozen_total - m_dry) / m_dry


def gic_wet_from_masses(m_frozen_total: float, m_dry: float) -> float:
    """Gravimetric ice content, WET basis ('absolute ice content', AWI) = (m_total - m_dry) / m_total.

    Strauss, Schirrmeister, Wetterich & Kunitsky (2014, EUCOP abstract): 'absolute ice content (related to the wet
    sample weight)'. Always < 1.
    """
    _check_nonneg(m_frozen_total=m_frozen_total, m_dry=m_dry)
    if m_frozen_total == 0:
        raise ValueError("m_frozen_total must be > 0")
    if m_frozen_total < m_dry:
        raise ValueError("total mass smaller than dry mass")
    return (m_frozen_total - m_dry) / m_frozen_total


def gic_dry_from_wet(gic_wet: float) -> float:
    """Dry-basis from wet-basis gravimetric content: w_dry = w_wet / (1 - w_wet).

    Karjalainen et al. (2022) Eq. (3) (after Phillips et al. 2015): 'dry GIC = wet GIC / (1 - wet GIC)'.
    Exact algebraic identity (same sample masses).
    """
    _check_nonneg(gic_wet=gic_wet)
    if gic_wet >= 1:
        raise ValueError("wet-basis content must be < 1 (it is a fraction of the total mass)")
    return gic_wet / (1.0 - gic_wet)


def gic_wet_from_dry(gic_dry: float) -> float:
    """Wet-basis from dry-basis gravimetric content: w_wet = w_dry / (1 + w_dry). Inverse of gic_dry_from_wet."""
    _check_nonneg(gic_dry=gic_dry)
    return gic_dry / (1.0 + gic_dry)


# ---------------------------------------------------------------------------------------------------------------
# Densities
def dry_density_from_masses(m_dry: float, v_total: float) -> float:
    """Dry bulk density of the frozen sample = m_dry / V_total (g/cm3). ADC (Kanevskiy) 'Dry Density'."""
    _check_nonneg(m_dry=m_dry, v_total=v_total)
    if v_total == 0:
        raise ValueError("v_total must be > 0")
    return m_dry / v_total


def dry_density_from_bulk(rho_bulk_frozen: float, gic_dry: float) -> float:
    """Dry density from frozen (wet) bulk density and dry-basis GIC: rho_d = rho_bulk / (1 + w). Exact identity."""
    _check_nonneg(rho_bulk_frozen=rho_bulk_frozen, gic_dry=gic_dry)
    return rho_bulk_frozen / (1.0 + gic_dry)


# ---------------------------------------------------------------------------------------------------------------
# Volumetric ice content
def vic_from_volumes(v_ice: float, v_total: float) -> float:
    """Volumetric ice content = V_ice / V_total (Harris et al. 1988 'ice content', volume basis)."""
    _check_nonneg(v_ice=v_ice, v_total=v_total)
    if v_total == 0:
        raise ValueError("v_total must be > 0")
    if v_ice > v_total:
        raise ValueError("ice volume exceeds sample volume")
    return v_ice / v_total


def vic_from_ice_mass(m_ice: float, v_total: float, rho_ice: float = RHO_ICE_PROJECT) -> float:
    """VIC from the mass of ice (water lost on drying) and the sample volume: (m_ice / rho_ice) / V_total.

    Method of the Kanevskiy Arctic Data Center files and of Shur et al. (2010, AKDOT FHWA-AK-RD-10-06, p. 13):
    'ratio of the volume of ice (mass of the ice in a sample / 0.9 g/cm3) to the volume of the whole sample'.
    """
    _check_nonneg(m_ice=m_ice, v_total=v_total, rho_ice=rho_ice)
    if v_total == 0 or rho_ice == 0:
        raise ValueError("v_total and rho_ice must be > 0")
    return (m_ice / rho_ice) / v_total


def vic_karjalainen_dbd(gic_dry: float, dry_bulk_density: float, rho_ice: float = RHO_ICE_PROJECT) -> float:
    """Karjalainen et al. (2022) method 'dbd' (Eq. 1, adapted from Bilskie 2001; Jelinski et al. 2019):

        VIC = GIC * DBD / Gi,   Gi = density of ice = 0.9

    gic_dry: dry-basis gravimetric ice content (fraction); dry_bulk_density: g/cm3 (dry mass / total frozen volume).
    Exact if DBD is the dry mass per frozen-sample volume. Karjalainen et al. report MAE 2.1 %VIC (SD 11.3) against
    911 measured core sections. Citation: doi:10.5194/essd-2022-144, section 2.2.1.
    """
    _check_nonneg(gic_dry=gic_dry, dry_bulk_density=dry_bulk_density, rho_ice=rho_ice)
    if rho_ice == 0:
        raise ValueError("rho_ice must be > 0")
    return gic_dry * dry_bulk_density / rho_ice


def vic_karjalainen_sg(gic_dry: float, specific_gravity: float, rho_ice: float = RHO_ICE_PROJECT) -> float:
    """Karjalainen et al. (2022) method 'sg' (Eq. 2, after Johnston 1981):

        VIC = (GIC * Gs / Gi) / (1 + GIC * Gs / Gi),   Gi = 0.9

    Gs per material class: 2.5 mineral (M), 2.0 mixed (MP), 1.5 organic/peat (P) (KARJALAINEN_GS).
    Assumes the frozen sample is solids + ice only (no air, unfrozen water neglected), i.e. ice-saturated.
    Karjalainen et al. report mean absolute difference 6.2 %VIC (SD 6.3) at n = 182 sites with both GIC and VIC.
    Note: the paper converts each SAMPLE before averaging; applying this to an averaged GIC gives a different
    (biased) result because the function is non-linear. Citation: doi:10.5194/essd-2022-144, section 2.2.2.
    """
    _check_nonneg(gic_dry=gic_dry, specific_gravity=specific_gravity, rho_ice=rho_ice)
    if rho_ice == 0:
        raise ValueError("rho_ice must be > 0")
    x = gic_dry * specific_gravity / rho_ice
    return x / (1.0 + x)


def vic_nieer_dry_density(gic_dry: float, dry_density: float, rho_ice: float) -> float:
    """Wang, Ran et al. (2026, Science Bulletin; NIEER) VIC from dry-basis GIC and soil DRY density.

    UNVERIFIED: the paper (doi:10.1016/j.scib.2026.02.028) could not be opened (publisher CAPTCHA). Implemented
    from the coding assistant's description ('GIC on a dry-mass basis, can exceed 100 %; Eqs 1-2 from their ref [28]')
    as the standard identity VIC = GIC * rho_d / rho_ice. rho_ice has NO default on purpose: their constant is unknown.
    """
    _check_nonneg(gic_dry=gic_dry, dry_density=dry_density, rho_ice=rho_ice)
    if rho_ice == 0:
        raise ValueError("rho_ice must be > 0")
    return gic_dry * dry_density / rho_ice


def vic_nieer_wet_density(gic_dry: float, wet_density: float, rho_ice: float) -> float:
    """Wang, Ran et al. (2026) VIC from dry-basis GIC and soil WET (frozen bulk) density. UNVERIFIED (see above).

    Standard identity: rho_d = rho_wet / (1 + GIC), hence VIC = GIC * rho_wet / ((1 + GIC) * rho_ice).
    """
    _check_nonneg(gic_dry=gic_dry, wet_density=wet_density, rho_ice=rho_ice)
    if rho_ice == 0:
        raise ValueError("rho_ice must be > 0")
    return gic_dry * wet_density / ((1.0 + gic_dry) * rho_ice)


def vic_from_vwc_shur_jorgenson(volumetric_water_content: float, factor: float = WATER_TO_ICE_VOLUME_FACTOR) -> float:
    """Shur & Jorgenson (1998, p. 994): 'Volumetric ice content (water content x 1.09)'.

    Converts a volumetric WATER content (volume of melt water / sample volume) to an ice volume fraction by the
    water-to-ice expansion factor 1.09.
    """
    _check_nonneg(volumetric_water_content=volumetric_water_content, factor=factor)
    return volumetric_water_content * factor


# ---------------------------------------------------------------------------------------------------------------
# Excess ice
def excess_ice_mass_supernatant(m_wet_total: float, m_wet_without_excess: float) -> float:
    """Mass of excess ice = frozen sample mass - mass of the thawed sample after decanting supernatant water.

    Kanevskiy Arctic Data Center files ('Excess ice, g' = 'Wet Soil Mass' - 'Wet Soil Mass without excess ice');
    the supernatant-water test of Pihlainen & Johnston (1963, Table I note b).
    """
    _check_nonneg(m_wet_total=m_wet_total, m_wet_without_excess=m_wet_without_excess)
    if m_wet_without_excess > m_wet_total:
        raise ValueError("mass without excess ice exceeds total mass")
    return m_wet_total - m_wet_without_excess


def eic_from_excess_ice_mass(m_excess_ice: float, v_total: float, rho_ice: float = RHO_ICE_PROJECT) -> float:
    """Excess-ice content (volumetric) = (m_excess / rho_ice) / V_total. ADC (Kanevskiy) 'Excess ice content, %'."""
    _check_nonneg(m_excess_ice=m_excess_ice, v_total=v_total, rho_ice=rho_ice)
    if v_total == 0 or rho_ice == 0:
        raise ValueError("v_total and rho_ice must be > 0")
    return (m_excess_ice / rho_ice) / v_total


def supernatant_water_fraction_pj1963(v_supernatant_water: float, v_total: float) -> float:
    """Pihlainen & Johnston (1963) jar test: supernatant (free) water after thaw as a fraction of the total volume.

    NOTE: this is a WATER volume; the corresponding excess-ICE volume is larger by rho_w/rho_ice (~1.09).
    """
    _check_nonneg(v_supernatant_water=v_supernatant_water, v_total=v_total)
    if v_total == 0:
        raise ValueError("v_total must be > 0")
    return v_supernatant_water / v_total


def gic_dry_without_excess(m_water_total: float, m_excess_ice: float, m_dry: float) -> float:
    """Gravimetric content of the matrix without excess ice = (m_water - m_excess) / m_dry ('GMC without EI', ADC)."""
    _check_nonneg(m_water_total=m_water_total, m_excess_ice=m_excess_ice, m_dry=m_dry)
    if m_dry == 0:
        raise ValueError("m_dry must be > 0")
    if m_excess_ice > m_water_total:
        raise ValueError("excess ice exceeds total water")
    return (m_water_total - m_excess_ice) / m_dry


def void_ratio_frozen_saturated(gic_dry: float, specific_gravity: float = GS_DEFAULT_MINERAL,
                                factor: float = WATER_TO_ICE_VOLUME_FACTOR) -> float:
    """Void ratio of ice-saturated frozen soil: e = 1.09 * W * Gs (Stephani, Fortier & Shur 2010, Eq. 3)."""
    _check_nonneg(gic_dry=gic_dry, specific_gravity=specific_gravity, factor=factor)
    return factor * gic_dry * specific_gravity


def thaw_strain_from_void_ratios(e_frozen: float, e_thawed: float) -> float:
    """Thaw strain = (e_frozen - e_thawed) / (1 + e_frozen) (one-dimensional settlement identity).

    Harris et al. (1988) 'thaw strain' = thaw settlement / original frozen thickness. Stephani et al. (2010) Eq. 2
    expresses thaw strain from initial and final void ratios; its printed form is not legible in the PDF text, so the
    standard identity is used here (UNVERIFIED against the printed equation).
    """
    _check_nonneg(e_frozen=e_frozen, e_thawed=e_thawed)
    return (e_frozen - e_thawed) / (1.0 + e_frozen)


# ---------------------------------------------------------------------------------------------------------------
# Visible ice
def visible_ice_fraction_from_thickness(sum_ice_thickness: float, sum_mineral_thickness: float) -> float:
    """Fraction of a described interval occupied by visible ice layers = sum(h_ice) / (sum(h_ice) + sum(h_mineral))."""
    _check_nonneg(sum_ice_thickness=sum_ice_thickness, sum_mineral_thickness=sum_mineral_thickness)
    tot = sum_ice_thickness + sum_mineral_thickness
    if tot == 0:
        raise ValueError("empty interval")
    return sum_ice_thickness / tot


def gostr58325_iciness_index(sum_ice_thickness: float, sum_mineral_thickness: float) -> float:
    """GOST R 58325-2018 section 7.1.3: I_i = sum(h_i) / sum(h_m) over a core segment holding >= 5 schlieren.

    As printed, the RATIO of ice to mineral thickness (it can exceed 1); convert to a fraction of the interval with
    gostr58325_index_to_fraction(). GOST 25100-2020 classes (Tables B.25-B.26) are expressed as fractions <= 1;
    whether field values are converted before classing is not stated in the standards read.
    """
    _check_nonneg(sum_ice_thickness=sum_ice_thickness, sum_mineral_thickness=sum_mineral_thickness)
    if sum_mineral_thickness == 0:
        raise ValueError("sum of mineral thickness must be > 0")
    return sum_ice_thickness / sum_mineral_thickness


def gostr58325_index_to_fraction(index: float) -> float:
    """Convert I_i = h_ice / h_mineral into the ice fraction of the interval: I / (1 + I)."""
    _check_nonneg(index=index)
    return index / (1.0 + index)


# ---------------------------------------------------------------------------------------------------------------
# Classes
GOST_ICINESS = {  # GOST 25100-2020 Tables B.25-B.27: (soil_group, basis) -> [(upper_incl, class_cyr, class_en)]
    ("rock", "i_i"): [(0.01, "слабольдистый", "slightly icy"), (0.05, "льдистый", "icy"), (float("inf"), "сильнольдистый", "very icy")],
    ("clayey", "i_i"): [(0.03, "нельдистый", "non-icy"), (0.20, "слабольдистый", "slightly icy"), (0.40, "льдистый", "icy"),
                        (0.80, "сильнольдистый", "very icy"), (float("inf"), "ледогрунт", "ice soil")],
    ("clayey", "i_tot"): [(0.20, "нельдистый", "non-icy"), (0.35, "слабольдистый", "slightly icy"), (0.50, "льдистый", "icy"),
                          (0.85, "сильнольдистый", "very icy"), (float("inf"), "ледогрунт", "ice soil")],
    ("sand", "i_tot"): [(0.20, "нельдистый", "non-icy"), (0.40, "слабольдистые", "slightly icy"), (0.60, "льдистые", "icy"),
                        (0.80, "сильнольдистые", "very icy"), (float("inf"), "ледогрунт", "ice soil")],
}


def gost_iciness_class(value: float, soil_group: str, basis: str) -> tuple[str, str]:
    """Russian iciness class (GOST 25100-2020 Tables B.25-B.27). value = fraction (d.e.); returns (Cyrillic, English).

    Upper limits are inclusive ('<='), as printed. soil_group in {'rock','clayey','sand'}; basis 'i_i' (visible ice
    inclusions) or 'i_tot' (total iciness). No Shur-school class exists (Shur reports measured contents).
    """
    _check_nonneg(value=value)
    key = (soil_group, basis)
    if key not in GOST_ICINESS:
        raise ValueError(f"no GOST iciness table for {key}")
    for upper, cyr, en in GOST_ICINESS[key]:
        if value <= upper:
            return cyr, en
    raise AssertionError("unreachable")


MF1994_SEDIMENT = {"sand": ("SPI", "SRI", "IRS", "IPS"), "aggregate": ("API", "ARI", None, None),
                   "mud": (None, None, "IRM", "IPM"), "diamicton": (None, None, "IRD", "IPD"),
                   "gravel": (None, None, None, "IPG"), "peat": (None, None, None, "IPP")}


def mf1994_cryofacies(vic: float, sediment: str) -> str | None:
    """Murton & French (1994) cryofacies code from volumetric ice content (fraction) and sediment kind.

    Limits as reproduced in French & Shur (2010) Table 4: pure ice 100 %; sediment-poor ice >75 %; sediment-rich
    ice >50 to <=75 %; ice-rich sediment 25 to <=50 %; ice-poor sediment <=25 %. Returns None when the table has
    no cryofacies for that combination (e.g. 'ice-rich peat' is not listed).
    """
    _check_nonneg(vic=vic)
    if vic > 1:
        raise ValueError("VIC is a fraction <= 1")
    if vic == 1:
        return "I"
    cols = MF1994_SEDIMENT.get(sediment)
    if cols is None:
        raise ValueError(f"unknown sediment kind {sediment!r}")
    idx = 0 if vic > 0.75 else 1 if vic > 0.50 else 2 if vic >= 0.25 else 3
    # 25 % itself: Table 4 prints '25 to <=50' AND '<=25' - the boundary is ambiguous; 0.25 goes to ice-rich here.
    return cols[idx]


# ---------------------------------------------------------------------------------------------------------------
# QC of the stated basis of gravimetric contents
def basis_check(values_pct, claimed_basis):
    """Plausibility of the stated basis of a column of gravimetric ice/water contents in PERCENT.

    claimed_basis: 'dry', 'wet' or 'unknown'. Returns a list of warning strings (empty = nothing suspicious).
    Rules (physics, not statistics):
      * wet basis cannot exceed 100 % (ice mass <= total mass);
      * dry basis of pure ice (wedge/massive ice segments) is unbounded; a dry-labelled column whose maximum is exactly
        100 % and that holds several values of exactly 100 % behaves like a wet basis (pure ice = 100 % of the mass).
        Example: PANGAEA.847262 'Water content, dry mass [%]', 19 of 43 values = 100, none > 100.
    """
    vals = [float(v) for v in values_pct if v is not None and str(v).strip() != ""]
    out = []
    if not vals:
        return out
    n100 = sum(1 for v in vals if v == 100.0)
    vmax = max(vals)
    if claimed_basis == "wet" and vmax > 100.0:
        out.append(f"wet basis but {sum(1 for v in vals if v > 100)} value(s) > 100 %: impossible -> probably dry basis")
    if claimed_basis == "dry" and vmax <= 100.0 and n100 >= 2:
        out.append(f"dry basis claimed but max = {vmax} % with {n100} values exactly 100 %: pure-ice segments read 100 % -> probably WET basis")
    if claimed_basis == "unknown":
        if vmax > 100.0:
            out.append("basis unknown; values > 100 % imply dry basis")
        elif n100 >= 2:
            out.append("basis unknown; repeated 100 % values suggest wet basis")
    return out


# ---------------------------------------------------------------------------------------------------------------
# Provenance-carrying derived values (required by the schema: never store a converted value alone)
@dataclass
class DerivedValue:
    quantity: str            # e.g. 'ICQ_VIC'
    value: float             # fraction
    method_code: str         # e.g. 'KAR2022_sg', 'KAR2022_dbd', 'NIEER2026_dry', 'ADC_mass_volume'
    inputs: dict = field(default_factory=dict)  # raw inputs incl. the raw GIC and its basis, densities used
    source: str = ""         # citation key
    verified: bool = True

    def as_record(self) -> dict:
        return asdict(self)


METHODS = {
    "KAR2022_dbd": (vic_karjalainen_dbd, ("gic_dry", "dry_bulk_density"), "KAR2022", True),
    "KAR2022_sg": (vic_karjalainen_sg, ("gic_dry", "specific_gravity"), "KAR2022", True),
    "NIEER2026_dry": (vic_nieer_dry_density, ("gic_dry", "dry_density", "rho_ice"), "WANG2026", False),
    "NIEER2026_wet": (vic_nieer_wet_density, ("gic_dry", "wet_density", "rho_ice"), "WANG2026", False),
}


def derive_vic(method_code: str, gic_raw: float, gic_basis: str, **params) -> DerivedValue:
    """Derive VIC from a raw GIC with a named published method and return value + full provenance.

    gic_raw: the GIC exactly as reported (fraction); gic_basis: 'dry' or 'wet'. Wet values are converted with
    gic_dry_from_wet() first (Karjalainen et al. 2022 Eq. 3) and the conversion is recorded.
    """
    if method_code not in METHODS:
        raise ValueError(f"unknown method {method_code}; known: {sorted(METHODS)}")
    if gic_basis not in ("dry", "wet"):
        raise ValueError("gic_basis must be 'dry' or 'wet'")
    fn, needed, src, verified = METHODS[method_code]
    gic_dry = gic_raw if gic_basis == "dry" else gic_dry_from_wet(gic_raw)
    kwargs = {"gic_dry": gic_dry}
    for k in needed[1:]:
        if k in params:
            kwargs[k] = params[k]
        elif k == "rho_ice" and method_code.startswith("KAR2022"):
            pass
        else:
            raise ValueError(f"method {method_code} needs {k}")
    if method_code.startswith("KAR2022") and "rho_ice" in params:
        kwargs["rho_ice"] = params["rho_ice"]
    value = fn(**kwargs)
    inputs = {"gic_raw": gic_raw, "gic_basis": gic_basis, "gic_dry_used": gic_dry}
    inputs.update({k: v for k, v in kwargs.items() if k != "gic_dry"})
    if method_code.startswith("KAR2022") and "rho_ice" not in inputs:
        inputs["rho_ice"] = RHO_ICE_PROJECT
    return DerivedValue("ICQ_VIC", value, method_code, inputs, src, verified)

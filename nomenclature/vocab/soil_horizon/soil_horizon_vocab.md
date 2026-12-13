# Soil horizon vocabulary for permafrost-affected soils (USDA / WRB 2022 / FAO 2006)

Part of the ground-ice sample database nomenclature (decision H. Lantuit, AWI). Soil horizons are a family the Shur
cryostratigraphy school does not cover, so this file uses the community standards for soils: **USDA Soil Taxonomy
(Keys to Soil Taxonomy, 13th ed., 2022)** and **WRB 2022 (4th ed.)**. FAO 2006 is included because most legacy
Eurasian and many AWI pedon descriptions use its symbols, and its `@` differs from WRB 2022's `@`.

## Files

| file | content |
|---|---|
| `soil_horizon_vocab.csv` | 252 terms: code, scheme, element_type, label, definition (paraphrase), permafrost_relevance, source (short form + page/table), status, applies_to |
| `crosswalk_usda_wrb.csv` | 97 USDA-to-WRB mappings: usda_code, wrb_code, relation, notes, source, level, basis |
| `build_vocab.py` | the only place the entries are written; regenerates both CSVs |
| `verify_counts.py` | recomputes every count in this file and in VERIFICATION.md and runs consistency checks |
| `sources/` | the PDFs actually read, text extractions, and the page images used where text extraction lost symbols |

Columns added to the specification (all trailing, so the specified columns keep their order):
`applies_to` in the vocabulary (master symbols a suffix may combine with, as printed in the source);
`level` (horizon_symbol / diagnostic / taxon) and `basis` (definition_comparison / published / own) in the crosswalk.
Element types added to the specified list: `layer` is used for non-horizon master layers (R, M, W, L, I);
also `designation` (a full designation such as Bjjg, attested in a source or built by its rules), `diagnostic`
(diagnostic horizons, materials and properties), `convention` (prefixes, ordering rules), `field_code` (WRB Field
Guide codes), `order` and `suborder` (USDA levels above the great group).
`permafrost_relevance`: high = describes frozen ground, ground ice, cryoturbation or organic layers typical of
permafrost soils; medium = common in permafrost soils but not specific to them; low = included for completeness of
the symbol set.

Counts (computed by `verify_counts.py`): vocabulary USDA 107, WRB 101, FAO2006 44. USDA suffixes 34 (the complete
KST 2022 list), WRB suffix rows 38 (36 symbols; `e` and `i` each have two meanings), FAO 2006 Table 85 rows 31.
Gelisol great groups 20 (Histels 5, Orthels 8, Turbels 7). Crosswalk relations: lossy 55, broader 16, no-equivalent 10,
narrower 8, exact 8. Taxon rows: 3 rest on a published statement, 26 are my own mapping.

## Relation semantics (crosswalk)

From the USDA term's point of view: `broader` = the WRB term is broader (every USDA case maps, WRB also covers more);
`narrower` = the WRB term is narrower; `lossy` = partial overlap, or a mapping that needs information the USDA code
does not carry (e.g. saturation, to choose WRB H or O); `no-equivalent` = no WRB symbol/term (wrb_code empty).
`exact` is used only where the two definitions state the same criterion.

## Key ambiguities (read before converting any designation)

1. **`f` means three different things.** USDA `f` = contains *permanent ice*; dry permafrost is `ff` (KST p.380).
   WRB 2022 `f` = *permafrost* (no separate dry symbol; the Field Guide records ice-bearing vs dry as codes I/T, Table
   8.82, p.208). FAO 2006 `f` = permanent ice or perennially <0 °C, with "(f)" optional for dry frozen layers (p.73).
   So USDA Cff -> WRB Cf (+ code T), and WRB Cf -> USDA Cf *or* Cff (needs the ice information).
2. **`@` does not exist in USDA.** It is absent from KST 2022 ch.18 and from the Field Book v3.0 (searched; the only
   `@` in KST is an e-mail address). In FAO 2006, `@` = *evidence of cryoturbation*, always last (Hi@) (pp.74-75),
   i.e. close to USDA `jj`. In WRB 2022, `@` = *cryogenic alteration* (p.228), which the Field Guide splits into ice
   wedge, ice lens, disrupted boundary, organic/mineral involutions and coarse/fine separation (Table 8.81). WRB
   2022 `@` is therefore broader than FAO 2006 `@` and USDA `jj`; a legacy "@" must be read with the scheme version.
   `@ρ` (WRB) = relict cryogenic alteration.
3. **`jj` vs WRB notation.** USDA `jj` (KST p.380) has no WRB symbol of its own; it maps to `@` (broader). The WRB
   Cryosol example sequence Oi-Ah-Bw@-Bwf-Cf (p.230) is the analogue of a USDA Bjj.
4. **Organic decomposition classes do not line up.** USDA uses rubbed fibre content: i >=40%, e 17-<40%, a <17%
   (KST pp.379-380). WRB 2022 and FAO 2006 use the share of recognizable dead plant tissue: i >2/3, e >1/6 to <=2/3,
   a <=1/6 (WRB p.226; FAO p.73). A USDA Oi with 40-67% fibre is a WRB e. The diagnostic fibric/sapric materials of
   KST (>=3/4 fibres, <1/6; p.40) are different again from the horizon suffixes of the same book.
5. **O vs H.** USDA has one organic master O. WRB 2022 and FAO 2006 split saturated organic layers (H, peat) from
   unsaturated ones (O). WRB uses ">30 consecutive days" for H and "<=30" for O in Annex 3 (p.225), but ">=30" for the
   histic and "<30" for the folic horizon (pp.46, 48): a layer saturated exactly 30 days is H by the diagnostic but O by
   the designation table. KST counts *cumulative* days (histic epipedon, Folistels); WRB counts *consecutive* days.
6. **Organic material threshold.** KST 2022: >=12% organic carbon (flat, p.7; earlier editions used 12-18% for wet
   soils, p.9). WRB 2022: >=20% SOC (p.91). A layer at 12-20% OC is a USDA O but a WRB mineral A/B with `h`.
7. **`g` and `r` are false friends.** USDA `g` = strong gleying (reduced/removed Fe) -> WRB `r` (strong reduction) or
   `l` (capillary/groundwater pattern). WRB/FAO `g` = *stagnic* (perched water) pattern. USDA `r` = weathered/soft
   bedrock (Cr) whereas WRB/FAO `r` = strong reduction: "Cr" means soft bedrock in USDA and a strongly reduced C layer
   in WRB. WRB saprolite is `Ce`.
8. **`d`, `i`, `e`, `h` change meaning with the scheme or the master.** WRB `d` = drained (USDA `d` = dense, which is
   WRB `δ`); WRB `i` on B = slickensides (USDA `ss`); WRB `e` on C = saprolite; USDA `h` is only illuvial (Bh) while
   WRB writes Ah for every humic topsoil.
9. **Cryic and Gelic are opposite in the two systems.** USDA cryic soil temperature regime = cold *without* permafrost
   (Cryofibrists etc., KST p.49); WRB Cryic qualifier = cryic horizon, i.e. permafrost within 100 cm (or 200 cm with
   cryogenic alteration) (p.131). USDA gelic regime is a mean-annual-temperature class (p.49; the text reads "0 °C or
   lower" for Gelic suborders and "1 °C or lower" for Gelisols, reproduced as printed); WRB Gelic = a layer <0 °C for
   >=2 years within 200 cm that does not qualify as Cryic (p.135). Never map by the word.
10. **Water and ice layers.** USDA W/Wf = water/ice within or beneath the soil, never above (KST p.379; Field Book
    p.4-3); USDA has no ice master and no ice percentage for Wf, while the glacic layer is >=30 cm with >=75% visible
    ice (KST p.44). WRB I = >=75% ice by volume, no thickness; WRB W = permanent water *above* the soil or between
    layers, may be seasonally frozen; I and W take no suffixes (pp.225, 228), so "Wf" is not a valid WRB designation.
    FAO 2006 I = ice lenses/wedges >=75% ice separating layers (p.70).
11. **Permafrost vs cryic horizon.** KST permafrost is a thermal condition of any material (p.46-47); the WRB cryic
    horizon is a soil horizon >=5 cm and cannot be in continuous rock (p.42; Galbraith et al. 2024 p.6). Hence
    shallow soils over frozen rock are Gelisols (often Turbels) but WRB Leptosols.
12. **Key order.** Gelisols key first in Soil Taxonomy; Histosols key before Cryosols in WRB. Organic permafrost soils
    are Histels in USDA and Cryic Histosols in WRB (Galbraith et al. 2024 p.6; Glina et al. 2024 p.10). Glacic is not
    a Histosol qualifier in WRB (p.95), so Glacistels lose their glacic layer at qualifier level.
13. **Turbic is not "Turbels".** WRB Turbic also applies to cryogenic alteration above a *seasonally* frozen layer
    (p.150); Turbels require permafrost.
14. **Buried horizons in cryoturbated soils.** FAO 2006 forbids `b` in cryoturbated soils (p.71); organic bodies
    dragged down by cryoturbation are `jj` (USDA) / `@` (WRB), not `b`. FAO 2006 also says `@` cannot be combined with `b` (p.75),
    whereas WRB 2022 explicitly writes `@b` and `fb` (p.229). USDA and WRB `b` are otherwise the same concept.
15. **Transitional horizons.** WRB allows H, O, I and R to combine only with a slash and W never (p.229), so the USDA
    Gelisol transitional OA (KST p.384) has no valid WRB form. WRB puts each master's suffixes after it (AhBw); USDA
    puts suffixes after the pair (BCg).
16. **Cementation.** USDA `m` is explicitly not used for ice-cemented permafrost (KST p.380). WRB `m` must follow the
    suffix of the cementing agent (p.227), so ice cement cannot be written with `m` either; use `f`.

## Gelisol suborders and great groups -> WRB (task c)

Only reference-group-level correlations were found in an opened source: Cryosols are "similar to Gelisols"
(Galbraith et al. 2024 p.5) and organic soils with permafrost are Cryic Histosols (p.6; Glina et al. 2024 p.10);
Leptosols are partly included in Turbels (p.6). These three rows carry `basis=published`. All 26 other taxon rows
(Turbels, Orthels and the 20 great groups, plus the four Cryo- Histosol great groups) are my own mapping from
the two keys and are all `lossy`. No published great-group correlation was opened (see UNVERIFIED in VERIFICATION.md).

## Sources (all opened; full text read for the pages cited)

- IUSS Working Group WRB. 2022. *World Reference Base for Soil Resources. International soil classification system for
  naming soils and creating legends for soil maps.* 4th edition (update with minor corrections 18 December 2022).
  International Union of Soil Sciences (IUSS), Vienna. ISBN 979-8-9862451-1-9.
  https://www.isric.org/sites/default/files/WRB_fourth_edition_2022-12-18.pdf (served from
  https://files.isric.org/public/documents/WRB_fourth_edition_2022-12-18.pdf). Used: Annex 3 Tables 10.1-10.2 and
  10.3-10.5 (pp.224-232); 3.1.8 cryic, 3.1.12 folic, 3.1.15 histic horizon (pp.42, 46, 48); 3.2.17 yermic properties
  (pp.83-84); 3.3.13 organic material (p.91); Key, Histosols and Cryosols (pp.95, 98); qualifiers (ch.5, pp.128-151);
  Field Guide 8.4.34 Tables 8.81-8.82 (p.208).
- Soil Survey Staff. 2022. *Keys to Soil Taxonomy*, 13th edition. USDA Natural Resources Conservation Service.
  Opened from the GPO copy https://www.govinfo.gov/content/pkg/GOVPUB-A57-PURL-gpo224020/pdf/GOVPUB-A57-PURL-gpo224020.pdf
  (the NRCS copy https://www.nrcs.usda.gov/sites/default/files/2022-09/Keys-to-Soil-Taxonomy.pdf reset the connection).
  Used: ch.2 p.7, p.9; ch.3 pp.14, 33, 40, 43-44, 46-47, 49; ch.4 p.67; ch.9 Gelisols pp.189-196; ch.10 pp.199-202;
  ch.18 Designations for Horizons and Layers pp.377-384.
- Schoeneberger, P.J., Wysocki, D.A., Benham, E.C., and Soil Survey Staff. 2012. *Field book for describing and sampling
  soils*, Version 3.0. NRCS, National Soil Survey Center, Lincoln, NE. Opened from the Minnesota BWSR copy
  https://bwsr.state.mn.us/sites/default/files/2018-12/WETLANDS_delin_Field_Book_Describing_Sampling_Soils_NRCS_2012.pdf
  (NRCS copy blocked). Used: pp.4-1 to 4-4 (master horizons, suffixes).
- FAO. 2006. *Guidelines for soil description*, 4th edition. Prepared by R. Jahn, H.-P. Blume, V.B. Asio, O. Spaargaren
  and P. Schad. FAO, Rome. ISBN 92-5-105521-1. https://www.fao.org/3/a0541e/a0541e.pdf (served from
  openknowledge.fao.org). Used: ch.5 pp.67-75 incl. Table 85 (p.72).
- Galbraith, J., Balks, M., Broll, G., Kabala, C., Lupachev, A., Unc, A. 2024. *WRB Documentation Centre Cryosols -
  Lecture Notes.* IUSS WRB Working Group / KU Leuven.
  https://ees.kuleuven.be/soil-monoliths/wrb-documentation-centre/wrb-reference-soil-groups/CRYOSOLS-Lecture-notes.pdf
  Used: pp.5-6.
- Glina, B., Bauriegel, A., Reintam, E., Roßkopf, N., Saurette, D. 2024. *WRB Documentation Centre Histosols - Lecture
  Notes* (v3). IUSS WRB Working Group / KU Leuven.
  https://ees.kuleuven.be/soil-monoliths/wrb-documentation-centre/wrb-reference-soil-groups/HISTOSOLS-Lecture-notes.pdf
  Used: p.10.
- Opened and searched for a Gelisol-WRB correlation table, none found: Tarnocai et al. 2009, *Soil organic carbon pools
  in the northern circumpolar permafrost region* (scanned reprint),
  https://www.fs.usda.gov/pnw/pubs/journals/pnw_2009_tarnocai001.pdf ; NSIDC, *Northern Circumpolar Soils Map, Version 1,
  User Guide*, https://nsidc.org/sites/default/files/ggd602-v001-userguide.pdf .

## Left out (deliberately)

- Field Book for Describing and Sampling Soils, 2024 or later versions: not opened (NRCS host blocked); the v3.0
  symbols are cross-checked against KST 2022 only. The KST 2022 V (vesicular) master is not among the Field Book v3.0 master horizons (pp.4-1 to 4-3).
- The Field Book v3.0 "aa (proposed) accumulation of anhydrite" suffix (p.4-3): marked proposed, not in KST 2022.
- WRB qualifiers outside the permafrost core: 14 of the 25 Cryosol principal qualifiers are included (Andic, Natric,
  Salic, Spodic, Retic, Calcic, Wapnic, Cambic, Skeletic, Subaquatic and Tidalic are not), and most supplementary ones.
- Subgroups and families of Soil Taxonomy (e.g. the Glacic and Nitric subgroups); mollic/umbric/argillic vs
  WRB mollic/umbric/argic horizon comparisons (named in notes, not compared).
- Canadian System of Soil Classification (Cryosolic order, Turbic/Static/Organic Cryosols) and the Russian
  classification (Cryozems): not opened here; a crosswalk to them is a separate task.
- Laboratory method codes, WRB Field Guide codes other than Tables 8.81-8.82, and the WRB colour symbols annex.

## Open decisions for the authors

- Store designations verbatim plus a `designation_scheme` (USDA-KST2022 / WRB2022 / FAO2006 / unknown) field; never
  normalise `@`, `f`, `g`, `r` without it.
- Whether to store the WRB Field Guide permafrost codes (I/T/N) and cryogenic-alteration codes per sample layer; they
  recover the USDA f/ff and jj distinctions that WRB symbols lose.

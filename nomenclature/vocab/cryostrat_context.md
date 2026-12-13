# Cryostratigraphic context (V3)

Position of a sample interval relative to the permafrost table, the permafrost genesis of the host, discontinuities,
pseudomorphs, cryostratigraphic unit types, and the Yedoma-domain stratigraphic units used by AWI/IRYP. Layer terms
follow French & Shur (2010) Fig. 1 (three-layer model of Shur et al. 2005 and four-layer model of Shur 1988); Shur
et al. (2005) itself was not opened. Field codes are those of Kanevskiy et al. (Arctic Data Center, Jago River 2018).
`group` separates independent attributes: an interval has one `layer`, optionally one `permafrost_genesis`, one
`popov_horizon`, any number of `feature`/`discontinuity` links, and a `strat_unit`.

## Terms

| code | group | label | broader | definition | field codes | source (location) | notes |
|---|---|---|---|---|---|---|---|
| CTX_AL | layer | active layer |  | Near-surface layer that thaws and freezes annually above permafrost (in field probing it includes the uppermost transient layer). | AL | FS2010 (section 2; Fig. 1A legend 1; HAR1988 'active layer' p. 13) | Burn (1998) discusses two definitions (FS2010). |
| CTX_AL_U | layer | active layer, unfrozen part (at sampling) | CTX_AL | Part of the active layer that was thawed at the time of sampling. | UFAL; ALU | ADC_JAGO (summary PDF Fig. 3 legend 'UFAL - unfrozen part of the active layer'; Table 1 code 'ALU') |  |
| CTX_AL_F | layer | active layer, frozen part (at sampling) | CTX_AL | Part of the active layer that was still/already frozen at the time of sampling (seasonally frozen). | FAL; ALF | ADC_JAGO (summary PDF Figs 2-3 'FAL - frozen part of the active layer'; Table 1 code 'ALF') |  |
| CTX_TZ | layer | transition zone (transition layer) |  | Layer at the interface between active layer and long-term permafrost, made of the transient layer and the intermediate layer. | TZ | FS2010 (Fig. 1B legend ('Together, the transient layer and intermediate layer comprise the Transition Layer')) | Shur et al. 2005 (not opened) uses 'transition zone'; FS2010 Fig. 1 caption writes 'Transition Layer'. |
| CTX_TL | layer | transient layer | CTX_TZ | Layer that alternates between seasonally frozen ground and permafrost over sub-decadal to centennial time (Fig. 1B: variations during ~30 years); ice-enriched buffer; in the Kular photo compact and ice-poor. | TL | FS2010 (section 2; Fig. 1A legend 2, Fig. 1B legend 2, Fig. 1C) | Via SHUR2005 (not opened). |
| CTX_IL | layer | intermediate layer | CTX_TZ | Ice-rich layer formed from the lower part of a former active layer as the permafrost table rose (mainly organic accumulation), containing aggradational ice; typically ataxitic/suspended cryostructure. | IL | FS2010 (Fig. 1B legend 3; Fig. 1C ('ice-rich with crustal (ataxitic) cryostructure'); section 9) | Kanevskiy field codes 'IL-PD', 'IL-WD', 'IL-PD-WD' (ADC_JAGO Table 1) are NOT defined in the dataset documents read; meaning unresolved. |
| CTX_PF | layer | permafrost (below the transition zone) |  | Ground remaining at or below 0 C for at least two consecutive years; here the long-term permafrost below the transition zone (freezing/thawing at century-millennial scales). | PF | FS2010 (section 2; Fig. 1B legend 4) |  |
| CTX_SFG | layer | seasonally frozen ground (no permafrost below) |  | Ground frozen seasonally outside permafrost (one-sided freezing). |  | FS2010 (section 2) |  |
| CTX_RAL | layer | relict (paleo-) active layer |  | Formerly thawed layer below the modern active layer, now perennially frozen; its top is a paleo-thaw unconformity. |  | FS2010 (section 8; Fig. 9; HAR1988 'active layer, relict' p. 13) |  |
| CTX_TALIK | layer | talik |  | A volume of perennially unfrozen ground above or inside permafrost. |  | STR2017 (p. 76 (Introduction)) | HAR1988 'talik' p. 81 (not quoted). |
| CTX_CRYOPEG | layer | cryopeg | CTX_TALIK | Unfrozen, cryotic (below 0 C) saline layer/lens within permafrost. |  | HAR1988 ('cryopeg' p. 22) |  |
| CTX_POP_SCH | popov_horizon | horizon of discontinuous (seasonal) cryohypergenesis |  | Popov's horizon equivalent to the active layer. |  | FS2010 (section 4 (citing Popov 1973)) | Via POPOV1973 (not opened). |
| CTX_POP_ACD | popov_horizon | horizon of active cryodiagenesis |  | Permafrost above the depth of zero annual amplitude; main zone of ice accumulation. |  | FS2010 (section 4) |  |
| CTX_POP_PCD | popov_horizon | horizon of passive cryodiagenesis |  | Permafrost below the depth of zero annual amplitude. |  | FS2010 (section 4) |  |
| CTX_GEN_SYN | permafrost_genesis | syngenetic permafrost |  | Permafrost formed at the same time as cold-climate sedimentation, the active-layer base aggrading upward. |  | FS2010 (section 3; Fig. 2A) | = TIM_SYN |
| CTX_GEN_EPI | permafrost_genesis | epigenetic permafrost |  | Permafrost formed after deposition of the host sediment or rock. |  | FS2010 (section 3; Fig. 2B) | = TIM_EPI |
| CTX_GEN_POLY | permafrost_genesis | polygenetic permafrost |  | Permafrost body with syngenetic and epigenetic parts. |  | FS2010 (section 3) | = TIM_POLY |
| CTX_GEN_PARASYN | permafrost_genesis | parasyngenetic permafrost |  | Lateral freezing of a lake talik during partial lake drainage (Katasonov 1962). |  | FS2010 (section 7; Fig. 8B) | = TIM_PARASYN |
| CTX_TU | discontinuity | thaw unconformity |  | Discontinuity in ground-ice nature/distribution produced by thaw and later refreezing (cryostructure, ice content, isotope or other contrasts across it). | T-U | FS2010 (section 8) |  |
| CTX_TU1 | discontinuity | primary thaw unconformity | CTX_TU | Unconformity at the base of the present (or residual) thaw layer (T-U1). | T-U1 | FS2010 (Fig. 10) |  |
| CTX_TU2 | discontinuity | secondary (relict / paleo-) thaw unconformity | CTX_TU | Earlier thaw unconformity now inside permafrost (T-U2). | T-U2 | FS2010 (Fig. 10; section 8) |  |
| CTX_PSEUDO_SOIL | feature | soil pseudomorph (ice-wedge cast) |  | Silt, sand or gravel filling the void of a thawed ice wedge (secondary infilling). |  | FS2010 (section 12; HAR1988 'ice-wedge cast' p. 52) |  |
| CTX_PSEUDO_ICE | feature | ice pseudomorph |  | Thermokarst-cave ice filling the void left by an eroded ice wedge. |  | FS2010 (section 12; Fig. 16) |  |
| CTX_SAND_WEDGE | feature | sand wedge |  | Wedge of primary sand filling of a thermal-contraction crack (not a replacement of ice). |  | HAR1988 ('sand wedge' p. 76; FS2010 section 11) |  |
| CTX_COMPOSITE_WEDGE | feature | composite wedge (sand-ice wedge) |  | Wedge filled by a combination of ice and soil (usually sand); primary and secondary filling. |  | HAR1988 ('composite wedge' p. 18; FS2010 section 11 and Fig. 5A) |  |
| CTX_TRUNC_WEDGE | feature | truncated (thaw-modified) ice wedge |  | Ice wedge partly thawed and truncated at a thaw unconformity. |  | FS2010 (Fig. 16; Fig. 18) |  |
| CTX_CRYOFACIES | unit_type | cryofacies |  | Sediment unit characterized by distinct ice lenses/layers, volumetric ice content and ice-crystal size; subdivided by cryostructure. |  | FS2010 (abstract; section 10; Table 4 (Murton & French 1994)) |  |
| CTX_CRYOFACIES_ASSEMBLAGE | unit_type | cryofacies assemblage |  | Several cryofacies forming a distinctive cryostratigraphic unit. |  | FS2010 (section 10) |  |
| CTX_CRYOSTRAT_UNIT | unit_type | cryostratigraphic (cryo-lithostratigraphic) unit |  | Unit defined by sediment and ice characteristics (e.g. CRREL tunnel units Sscs, Snscs, Sor, Ssor, Gr). |  | FS2010 (Table 3 (Bray et al. 2006)) |  |
| CTX_U_YEDOMA | strat_unit | Yedoma (Yedoma Ice Complex) |  | Late Pleistocene ice- and organic-rich syngenetic permafrost deposits with large syngenetic ice wedges, in unglaciated Beringia. | IC; YIC | STR2017 (p. 75-76; KAN2022 p. 1-2) | 'Ice Complex' is the Russian-literature term (ледовый комплекс). |
| CTX_U_THERMOKARST | strat_unit | thermokarst (alas) deposits |  | Deposits of thermokarst lakes and basins formed on degraded Yedoma (Holocene). |  | STR2017 (p. 80 (carbon inventories: thermokarst deposits)) |  |
| CTX_U_TABERAL | strat_unit | taberal deposits (taberite) |  | Former Yedoma sediments thawed in situ in a talik below a large water body, with loss of original cryostructure and compaction; refrozen or unfrozen. |  | STR2017 (p. 80 (after Kaplina 1981)) |  |

## Sources

- **ADC_JAGO** (opened): Kanevskiy, M., Jorgenson, M.T., Liljedahl, A., Daanen, R.P., Shur, Y.L. (2020). Cryostratigraphy and ground-ice content of the upper permafrost at the Jago River study site, Northern Alaska, July-August 2018. Arctic Data Center (files Jago_2018_Moisture_content.csv, Jago_Aug_2018_boreholes_summary.pdf, EML). https://doi.org/10.18739/A22J6853K
- **FS2010** (opened): French, H., Shur, Y. (2010). The principles of cryostratigraphy. Earth-Science Reviews 101(3-4), 190-206. https://doi.org/10.1016/j.earscirev.2010.04.002
- **HAR1988** (opened): Harris, S.A., French, H.M., Heginbottom, J.A., Johnston, G.H., Ladanyi, B., Sego, D.C., van Everdingen, R.O. (1988). Glossary of permafrost and related ground-ice terms. National Research Council of Canada, Associate Committee on Geotechnical Research, Technical Memorandum 142. https://doi.org/10.4224/20386561
- **KAN2022** (opened): Kanevskiy, M., Shur, Y., Bigelow, N.H., Bjella, K.L., Douglas, T.A., Fortier, D., Jones, B.M., Jorgenson, M.T. (2022). Yedoma cryostratigraphy of recently excavated sections of the CRREL Permafrost Tunnel near Fairbanks, Alaska. Frontiers in Earth Science 9, 758800. https://doi.org/10.3389/feart.2021.758800
- **POPOV1973** (NOT OPENED - via:FS2010): Popov, A.I. (1973). Cryolithogenesis... (three permafrost horizons). NOT OPENED; content via FS2010 section 4.
- **SHUR2005** (NOT OPENED - via:FS2010): Shur, Y., Hinkel, K.M., Nelson, F.E. (2005). The transient layer: implications for geocryology and climate-change science. Permafrost and Periglacial Processes 16, 5-17. NOT OPENED (paywall); layer definitions taken from FS2010 Fig. 1 caption. https://doi.org/10.1002/ppp.518
- **STR2017** (opened): Strauss, J., Schirrmeister, L., Grosse, G., Fortier, D., Hugelius, G., Knoblauch, C., Romanovsky, V., Schaedel, C., Schneider von Deimling, T., Schuur, E.A.G., Shmelev, D., Ulrich, M., Veremeeva, A. (2017). Deep Yedoma permafrost: a synthesis of depositional characteristics and carbon vulnerability. Earth-Science Reviews 172, 75-86. https://doi.org/10.1016/j.earscirev.2017.07.007

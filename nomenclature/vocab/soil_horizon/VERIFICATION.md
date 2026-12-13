# VERIFICATION — soil/horizon vocabulary (WRB / USDA / FAO 2006)

Status: COMPLETE (2026-10-02). Deliverables: `soil_horizon_vocab.csv`, `crosswalk_usda_wrb.csv`, `soil_horizon_vocab.md`,
this file; generator `build_vocab.py`; checker `verify_counts.py` (last output saved in `verify_counts_output.txt`: 66 PASS, 0 FAIL).

## 1. Sources opened (all in `sources/`, each PDF ends with `%%EOF`)

| file | what | opened from | size (bytes) | pages |
|---|---|---|---|---|
| wrb_2022.pdf | IUSS Working Group WRB 2022, WRB 4th ed. (update 18 Dec 2022) | https://www.isric.org/sites/default/files/WRB_fourth_edition_2022-12-18.pdf (redirected to https://files.isric.org/public/documents/WRB_fourth_edition_2022-12-18.pdf) | 6019716 | 236 |
| kst2022.pdf | Soil Survey Staff 2022, Keys to Soil Taxonomy 13th ed. | https://www.govinfo.gov/content/pkg/GOVPUB-A57-PURL-gpo224020/pdf/GOVPUB-A57-PURL-gpo224020.pdf (GPO official mirror; the NRCS URL reset the connection 3 times) | 21484853 | n/a |
| fieldbook_v3_2012.pdf | Schoeneberger et al. 2012, Field Book v3.0 | https://bwsr.state.mn.us/sites/default/files/2018-12/WETLANDS_delin_Field_Book_Describing_Sampling_Soils_NRCS_2012.pdf (state mirror; NRCS URL blocked) | 7240073 | n/a |
| fao_2006_guidelines_soil_description.pdf | FAO 2006 Guidelines for soil description, 4th ed. | https://www.fao.org/3/a0541e/a0541e.pdf (redirected to openknowledge.fao.org bitstream 587935ca-862d-4471-9496-7f114631225f) | 683886 | 109 |
| kuleuven_CRYOSOLS_lecture_notes.pdf | Galbraith et al. 2024, WRB Documentation Centre Cryosols lecture notes | https://ees.kuleuven.be/soil-monoliths/wrb-documentation-centre/wrb-reference-soil-groups/CRYOSOLS-Lecture-notes.pdf | 966730 | n/a |
| kuleuven_HISTOSOLS_lecture_notes.pdf | Glina et al. 2024, WRB Documentation Centre Histosols lecture notes v3 | https://ees.kuleuven.be/soil-monoliths/wrb-documentation-centre/wrb-reference-soil-groups/HISTOSOLS-Lecture-notes.pdf | 1338886 | n/a |
| tarnocai_2009_gbc.pdf | Tarnocai et al. 2009 GBC (checked for a WRB correlation table: none found) | https://www.fs.usda.gov/pnw/pubs/journals/pnw_2009_tarnocai001.pdf | 4363621 | 11 |
| nsidc_ggd602_userguide.pdf | NSIDC Northern Circumpolar Soils Map v1 user guide (checked for a correlation table: none found) | https://nsidc.org/sites/default/files/ggd602-v001-userguide.pdf | 65912 | 8 |

Page offsets established: WRB printed page = PDF page; KST printed page = PDF page - 8; FAO 2006 printed page = PDF page - 11;
Field Book pages are section-numbered (4-2, 4-3, 4-4 = PDF pp. 212, 213, 214).

## 2. Checks done (text extraction with pdftotext; images rendered with Ghostscript where symbols were lost)

- WRB 2022 Annex 3 (pp. 224-232): Table 10.1 master symbols (p. 225), Table 10.2 suffixes (pp. 226-228), combination rules (pp. 228-229),
  transitional layers (p. 229), layer sequences/examples (pp. 229-232). Pages 225-229 rendered to PNG (`sources/img/wrb_p001..005.png` = PDF pp. 225-229)
  because the Greek-letter suffixes (alpha, beta, gamma, delta, lambda, rho, sigma, tau, phi) and the inequality signs are lost in text extraction.
  Read from image: `@` = "Cryogenic alteration." (p. 228), combinable with H, O, A, E, B, C; `f` = "Permafrost" (p. 226), combinable with H, O, A, E, B, C.
- WRB 2022 cryic horizon (p. 42, image checked: >= 2 consecutive years; >= 5 cm), histic horizon (p. 48, image checked: >= 30 consecutive days; >= 10 cm),
  Histosols key + qualifier lists (p. 95, image checked), Cryosols key + qualifier lists (p. 98, image checked), Gelic and Glacic qualifiers (p. 135, image checked).
- KST 2022 ch. 18 "Designations for Horizons and Layers" (pp. 377-384) read in full from text extraction.
  `@` does NOT occur anywhere in the KST 2022 text except in an e-mail address (computed: grep for "@" in the whole extracted text -> 1 line, the USDA e-mail).
  `@` does NOT occur in the Field Book v3.0 extracted text (computed: 0 lines).
- KST 2022 soil temperature regimes (p. 49) rendered to image to confirm the gelic/cryic regime wording.
- FAO 2006 Table 85 (p. 72) rendered to image (`sources/img/fao_p083.png`); suffix explanations pp. 72-75 and master horizons pp. 67-71 read from text.
  FAO 2006 `@` = "Evidence of cryoturbation", always written last (e.g. Hi@) (pp. 74-75).
- KST 2022: Gelisols key to suborders and great groups (pp.189, 191, 195-196), key to orders (p.67), organic soil materials (p.7, p.9),
  fibric/hemic/sapric materials (p.40), histic epipedon (p.14), anhydrous conditions (p.33), cryoturbation (p.43), gelic materials and
  glacic layer (p.44), permafrost (pp.46-47), Cryo- great groups of Histosols (pp.199-202) read from text extraction.
- Field Book v3.0 pp.4-1 to 4-4 read from text extraction (O/A/E on 4-1, B on 4-2, C/L/W/M/R and suffixes a-c on 4-3, suffixes co-m on 4-4).
  The V master is not in its master list (checked pp.4-1 to 4-3).
- WRB 2022 further pages rendered and read as images because inequality signs are lost in the text: pp.131 (Cryic, Dorsic), 136 (Hemic,
  Haplic, Histic), 139 (Leptic), 143 (Oxyaquic), 145 (Reductaquic, continued from p.144), 146 (Sapric), 150 (Turbic, Relictiturbic, Umbric).
- Galbraith et al. 2024 (Cryosols lecture notes) pp.5-6 and Glina et al. 2024 (Histosols lecture notes) p.10 read from text.

## 3. Counts (all computed by `verify_counts.py`; numbers below copied from its output)

- Vocabulary rows: 252 (USDA 107, WRB 101, FAO2006 44); all 252 status = verified. permafrost_relevance: high 123, medium 57, low 72.
- USDA: suffixes 34 = the suffix headings parsed from the KST 2022 ch.18 text (a b c co d di e f ff g h i j jj k kk m ma n o p q r s se ss t
  u v w x y yy z), check PASS; masters/layers 10 (O L V A E B C R M W) + Wf; great groups 24 (20 Gelisol: Histels 5, Orthels 8, Turbels 7;
  4 Cryo- Histosols); each Gelisol great-group name found in the KST Gelisols key text (20 PASS).
- WRB: suffix rows 38 = 36 distinct symbols (26 Latin letters + @ + 9 Greek; e and i have two meanings each). The text parser recovered
  25 of the 27 Latin/@ symbols from the Annex 3 text; k and x were missed by the parser (layout) and were read from the rendered pages
  227-228; the 9 Greek symbols (α β γ δ λ ρ σ τ φ) were read from the rendered p.228. Masters 9 (H O A E B C R I W) PASS.
- FAO 2006: Table 85 rows 31 (transcribed from the rendered p.72); masters 10 (H O A E B C R I L W) PASS.
- '@' occurrences: whole KST 2022 text 1 line (an e-mail address); Field Book v3.0 text 0 lines; FAO 2006 text 5 lines (copyright-page e-mail, Table 85,
  two lines of the @ explanation, and the convention '@ is always used last, and cannot be combined with b', p.75).
- Crosswalk rows: 97 (horizon_symbol 55, diagnostic 13, taxon 29). Relations: lossy 55, broader 16, no-equivalent 10, narrower 8, exact 8.
  Basis: definition_comparison 68, own 26, published 3. Every USDA suffix (34) has at least one crosswalk row (PASS); every usda_code exists
  in the vocabulary (PASS); every no-equivalent row has an empty wrb_code and vice versa (PASS).
- Cryosols principal qualifiers transcribed from the rendered p.98: 25; 14 of them are in the vocabulary.

## 4. UNVERIFIED / not opened

- Field Book for Describing and Sampling Soils 2024 (or any version after 3.0): NOT OPENED (NRCS host resets connections). Whether it
  added '@' or changed f/ff/jj is UNVERIFIED.
- NRCS-hosted originals of KST 2022 and Field Book v3.0: not opened; the GPO (govinfo) and Minnesota BWSR copies were used. Both carry the
  official title pages and citation text; byte identity with the NRCS files is UNVERIFIED.
- Great-group-level Gelisol -> WRB correlation: no published source opened. The 26 rows with basis=own are my mapping from the two keys
  (all marked lossy). A published table (e.g. in the Canadian/US/Russian correlation literature or the Northern Circumpolar Soil Carbon
  Database documentation) would be needed to upgrade them; none was found in Tarnocai et al. 2009 or the NSIDC NCSM v1 user guide.
- The Galbraith et al. 2024 statements (Cryosols ~ Gelisols; organic permafrost soils = Cryic Histosols; Leptosols partly in Turbels) are
  used as published at reference-group level; they are lecture notes, not a formal correlation table.
- Mollic/umbric/argillic (USDA) vs mollic/umbric/argic (WRB) definitions were NOT compared; mappings that rely on them are flagged in notes.
- Tarnocai et al. 2009 journal volume/DOI: not extracted (scanned reprint); cited by title and URL only.
- KST 2022 p.49 gelic regime wording ("1 °C or lower (in Gelisols)") is reproduced as printed; whether it is intended is not resolved.

## 5. Method notes

- Text: pdftotext (raw and -layout). Page location: `sources/pagefind.py` (splits the text on form feeds, so page numbers are PDF pages,
  converted to printed pages by the offsets in section 1). Images: Ghostscript 10.08 png16m/pnggray at 90-110 dpi into `sources/img/`.
- Definitions in the CSV are my paraphrases of the cited pages, not quotations.

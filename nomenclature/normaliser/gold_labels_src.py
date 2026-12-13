"""Hand labels for the gold sample (normaliser/gold_sample.csv) -> writes normaliser/gold_labels.csv.

Labelled by the nomenclature agent from the raw string + column hint only (normaliser output not shown).
Convention: the codes a curator should store for that string under the profile of its field_hint
(normaliser/normaliser.py PROFILES): e.g. an ice-wedge sample in an 'ice_type' column -> CS_WI|GEN_WEDGE|FORM_WEDGE|MAT_ICE;
in a free description -> CS_WI|GEN_WEDGE|FORM_WEDGE (material codes are not inferred from descriptions).
'' = nothing in the string maps to the vocabularies (correct output is no code).
"""
import csv
import os

HERE = os.path.dirname(os.path.abspath(__file__))
WEDGE_IT = "CS_WI|GEN_WEDGE|FORM_WEDGE|MAT_ICE"
WEDGE_D = "CS_WI|GEN_WEDGE|FORM_WEDGE"

LABELS = {
    # ---- dev
    "S03178": ("CTX_IL|HS_FAM_ORGMIN", ""), "S03177": ("CTX_IL|HS_FAM_SILT", ""), "S03190": ("CTX_AL_F|HS_FAM_ORGMIN", ""),
    "S03345": ("CS_CR", ""), "S03346": ("CS_PRH", ""),
    "S03285": ("", "temperature note"), "S03271": ("", "excess unfrozen WATER, not excess ice"),
    "S03289": ("CS_PRH", "Vx inside free text (NRC Vx -> CS_PRH, lossy)"), "S03266": ("CS_PRH", ""), "S03265": ("CS_RT", ""),
    "S03417": ("CTX_U_YEDOMA", ""), "S03416": ("CTX_U_YEDOMA", ""),
    "S00015": ("CS_LAY|CS_SUS|ICQ_VISIBLE", "basal = narrower suspended"), "S00337": ("CS_LAY", ""), "S00075": ("CS_LEN", ""),
    "S00095": ("CS_RTCH", "chaotic net of lenses"), "S00215": ("", ""), "S00043": ("CS_RTCH", ""), "S00051": ("CS_MLEN", ""),
    "S00016": ("CS_LAY|CS_LEN", "cross-laminated = cross-layered"), "S00076": ("CS_WI", "ambiguous: >80 % ice at wedge margin"),
    "S00124": ("CS_LEN", ""), "S00036": ("CS_LEN", ""), "S00253": ("CS_NS|CS_LAY", "Russian-style massive"), "S00326": ("CS_MA", "ambiguous: vertically layered ice of a 'central stock'"),
    "S00241": ("CS_LAY", "curved, parallelism unknown"), "S00038": ("", "empty"), "S00065": ("CS_RT", "vertical + horizontal bands = net"),
    "S00031": ("CS_MLEN", ""), "S00185": ("CS_LEN|CS_LAY", ""), "S00018": ("CS_RT", ""), "S00385": ("", "meaning unclear"), "S00040": ("CS_LEN", ""),
    "S00121": ("CS_LEN|CS_NS", ""), "S00196": ("ICQ_UNSPEC", ""), "S00195": ("GEN_SEG|FORM_LENS", "0.5 m lens: massive, not CS_LEN"),
    "S00703": ("MAT_REMAINS", ""), "S01847": (WEDGE_IT, ""), "S00773": (WEDGE_IT, ""), "S00902": ("MAT_ICE", ""), "S00938": ("MAT_ICE", ""),
    "S01825": ("MAT_WATER_REF", "pond water"), "S00694": ("MAT_REMAINS", ""), "S00904": ("MAT_ICE|HS_FAM_LOAM", "loam inclusions in ice"),
    "S01853": (WEDGE_IT, ""), "S01138": ("GEN_INTR|MAT_ICE", "blister ice = intrusive (HAR1988)"), "S00879": ("MAT_ICE", ""), "S00880": ("MAT_ICE", ""),
    "S00600": ("MAT_ORG|HS_FAM_PEAT", ""), "S00877": ("MAT_ICE|HS_TX_SL", ""), "S02240": ("GEN_SEG|MAT_ICE", "texture(-forming) ice; lossy"),
    "S01137": (WEDGE_IT, ""), "S00604": ("GEN_SEG|MAT_ICE", ""), "S00462": ("MAT_WATER_REF", ""), "S01851": (WEDGE_IT, ""), "S00937": ("MAT_ICE", ""),
    "S01852": ("GEN_SEG|MAT_ICE", ""), "S00688": ("FORM_VEIN|MAT_ICE|CS_VN", ""), "S00900": ("MAT_ICE", ""), "S00868": ("FORM_ICE_SOIL|MAT_ICE", ""),
    "S00317": ("", "ice description without any vocabulary term"), "S01121": ("GEN_SEG|MAT_ICE|HS_TX_SL", ""), "S00702": ("MAT_SED", ""),
    "S00547": ("CS_MA|FORM_MASSIVE|MAT_ICE", ""), "S01144": ("MAT_WATER_REF", ""), "S00881": ("MAT_ICE", "layered = ice fabric, not a cryostructure"),
    "S00460": ("GEN_SEGINTR|MAT_ICE", ""), "S00867": ("MAT_ICE", ""), "S00929": ("CS_MA|FORM_MASSIVE|MAT_ICE", ""),
    "S00917": ("HS_FAM_SAND|HS_FAM_CLAY|CS_LEN", "sediment sample with lenticular cryostructure"), "S00637": ("GEN_SEG|MAT_ICE|HS_FAM_PEAT", ""),
    "S00323": ("", ""), "S00693": ("MAT_REMAINS", ""), "S00705": ("MAT_REMAINS", ""),
    "S03301": ("", ""), "S03300": ("", "OCR garble of 'Ice soft, cloudy, milky white'"),
    "S03332": ("HS_FAM_SILT|CS_MBRD|CS_MLEN|CS_VN", ""), "S03318": ("HS_FAM_SILT|CS_LATMLEN", ""), "S03319": ("HS_FAM_SILT|CS_MLEN|CS_PS", ""),
    "S03331": ("HS_FAM_SILT|CS_LATMLEN|CS_MLEN", ""),
    "S03338": ("HS_FAM_DIAMICTON|HS_FAM_ORGMIN|CS_MPRH|CS_LEN|CS_SUS", "porous visible per crosswalk"),
    "S03334": ("HS_FAM_ORGMIN|CS_MLEN|FORM_LENS", ""),
    "S03410": ("CS_SEG", "OCR of сегрегационно-шлировая"), "S03411": ("CS_SEG", ""), "S03394": ("CS_RT", ""), "S03380": ("CS_LAY", ""),
    "S03383": ("CS_RT|CS_LAY", ""), "S03357": ("CS_LAY", ""), "S03361": ("CS_LAY", ""), "S03393": ("CS_NS|CS_SEG", ""),
    "S03415": ("CS_SUS", "basal-massive = basal (VTY1974)"), "S03358": ("CS_MICRO", ""),
    # ---- heldout
    "S03211": ("", "unknown codes PSP/oss"), "S03198": ("HS_FAM_ORGMIN", "QSP unknown"), "S03201": ("CTX_IL|HS_FAM_ORGMIN", "sand+peat"),
    "S03210": ("", "unknown codes"), "S03449": ("", ""), "S03425": ("", ""), "S03483": ("", ""), "S03535": ("CTX_U_YEDOMA", ""), "S03428": ("", ""),
    "S03513": ("", ""), "S02763": ("HS_FAM_SAND", ""), "S00982": ("", ""), "S02361": ("", ""), "S00651": ("", ""), "S01786": ("", ""), "S02313": ("", "sample label"),
    "S02616": ("", ""), "S01662": ("HS_FAM_GRAVEL|HS_FAM_LOAM|CS_NS", "CS: massive = cryostructure"), "S00278": ("", "ice description"),
    "S02285": ("", ""), "S02496": ("", ""), "S01095": (WEDGE_D, ""), "S02986": ("", ""), "S01127": (WEDGE_D, ""), "S02298": ("", ""),
    "S01506": ("HS_FAM_SAND|HS_TX_SL|HS_FAM_GRAVEL", ""), "S02218": ("", ""), "S01513": ("HS_FAM_LOAM|HS_FAM_GRAVEL|CS_LAY", "icy interlayers"),
    "S02455": ("", ""), "S02701": ("", ""), "S02368": ("", ""), "S02780": ("HS_FAM_SAND|HS_FAM_GRAVEL", ""), "S02073": ("", ""), "S02279": ("", ""),
    "S00165": ("HS_FAM_PEAT", "ice wedges only as location"), "S02898": ("", ""), "S01098": ("HS_FAM_PEAT", ""), "S02784": ("HS_FAM_GRAVEL", "clast"),
    "S02726": ("", ""), "S02587": ("", ""), "S00222": ("HS_FAM_SAND|HS_FAM_PEAT", ""), "S01561": ("FORM_ICE_SOIL|HS_FAM_SILT|HS_FAM_GRAVEL", "'ice ground' = ice soil"),
    "S01362": ("HS_FAM_SAND|HS_FAM_PEAT", ""), "S02365": ("", ""), "S03043": ("", ""), "S01333": ("HS_TX_SL", ""), "S00683": ("", ""), "S00948": ("", ""),
    "S02374": ("", ""), "S03061": ("HS_FAM_SAND", "German KA abbreviations fS-mS"), "S00728": ("TIM_SYN|" + WEDGE_D + "|CTX_U_YEDOMA", ""),
    "S02465": ("CTX_U_YEDOMA", "'Icecomplex'"), "S00005": ("HS_FAM_SAND|HS_FAM_PEAT|HS_FAM_SILT", "bedding/layers are sedimentary"), "S02443": ("", ""),
    "S01000": ("", "soil horizon O: other vocabulary"), "S03018": ("", ""), "S00131": ("", ""), "S02561": ("", ""), "S02751": ("HS_FAM_GRAVEL", ""), "S00681": ("", ""),
    "S01726": ("", ""), "S02161": ("", ""), "S02297": ("", ""), "S01595": ("HS_FAM_CLAY", "clay inclusions in ice"), "S01023": (WEDGE_D, ""), "S02398": ("", ""),
    "S01769": ("", ""), "S01285": ("", ""), "S01677": ("HS_FAM_GRAVEL|HS_FAM_LOAM|CS_NS|GEN_PORE", ""), "S02379": ("", ""), "S02158": ("", ""), "S02373": ("", ""),
    "S02210": ("", ""), "S02493": ("", ""), "S00402": ("HS_FAM_SILT|HS_FAM_SAND", ""), "S00481": ("", ""), "S01080": (WEDGE_D, ""), "S02091": ("", ""),
    "S01814": ("", "soil horizon Bg"), "S00843": (WEDGE_D + "|CTX_U_YEDOMA", ""), "S01742": ("", ""), "S02115": (WEDGE_D, ""), "S03153": ("", ""),
    "S01570": ("HS_FAM_GRAVEL|HS_FAM_SAND|HS_TX_SL|CS_NS|CS_PS", ""), "S02340": ("", ""), "S02716": ("", ""), "S03071": ("", ""),
    "S01175": ("", "sedimentary massive/bedding"), "S01839": ("HS_FAM_PEAT", ""), "S00832": (WEDGE_D, ""), "S02473": ("", ""), "S01344": ("HS_FAM_SAND", ""),
    "S01522": ("HS_FAM_LOAM|HS_FAM_PEAT|CS_NS", ""), "S01688": ("HS_FAM_PEAT", ""), "S02445": ("", ""), "S02295": ("", ""), "S00983": ("", ""),
    "S02793": ("HS_FAM_SILT|HS_FAM_CLAY", ""), "S00519": ("", ""), "S01671": ("", ""), "S00224": ("HS_TX_SL|HS_FAM_PEAT", "layered/lenses are sedimentary"),
    "S00358": ("HS_FAM_SAND", ""), "S00609": ("HS_FAM_SAND|HS_FAM_PEAT", ""), "S01173": ("HS_FAM_DIAMICTON", ""), "S01459": ("", ""), "S01755": ("", ""),
    "S01737": ("", ""), "S01348": ("HS_FAM_SILT|HS_FAM_PEAT|HS_FAM_SAND", ""), "S02812": ("HS_FAM_SAND", ""), "S02777": ("HS_FAM_SAND|HS_FAM_PEAT", ""),
    "S03031": ("", ""), "S02442": ("", ""), "S01773": ("", ""), "S01635": ("HS_FAM_GRAVEL|HS_FAM_SAND|CS_PS", ""), "S01515": ("FORM_ICE_SOIL|ICQ_UNSPEC", ""),
    "S02566": ("", ""), "S01565": ("HS_FAM_GRAVEL|HS_FAM_LOAM|CS_NS|GEN_PORE", ""), "S02886": ("", ""), "S00028": ("", ""), "S02753": ("HS_FAM_SAND", ""),
    "S01488": ("HS_FAM_SILT|HS_FAM_GRAVEL|HS_FAM_SAND", ""), "S02699": ("", ""), "S01700": ("", ""), "S02918": ("HS_FAM_TEPHRA", ""),
    "S01621": ("HS_FAM_PEAT|HS_FAM_LOAM", ""), "S00113": ("HS_FAM_PEAT", ""), "S02087": ("", ""), "S00145": ("FORM_ICE_SOIL|HS_FAM_ORGMIN", ""),
    "S02130": ("", ""), "S02307": ("", ""), "S02213": ("", ""), "S02575": ("", ""), "S02446": ("", ""), "S02732": ("", ""), "S02116": ("", "PSI = sample code here"),
    "S02190": ("", ""), "S01108": ("HS_FAM_SAND|CS_NS", "layered = sedimentary"), "S00150": ("HS_FAM_SILT", ""), "S00128": ("", ""), "S02145": ("", ""),
    "S02738": ("HS_FAM_SILT|HS_FAM_CLAY", ""), "S00408": ("HS_FAM_SAND", ""),
    "S02256": ("MAT_SED", ""), "S01941": ("MAT_REMAINS", ""), "S01890": ("MAT_REMAINS", ""), "S01982": ("MAT_REMAINS", ""), "S02693": ("MAT_REMAINS", "moss taxon"),
    "S00503": ("MAT_SED", ""), "S01961": ("MAT_REMAINS", ""), "S02036": ("MAT_REMAINS", ""), "S02692": ("MAT_REMAINS", ""), "S01946": ("MAT_REMAINS", ""),
    "S01952": ("MAT_ORG|HS_FAM_PEAT", ""), "S00795": ("MAT_ORG|HS_FAM_PEAT", ""), "S00586": ("MAT_REMAINS", ""), "S02058": ("MAT_REMAINS", ""),
    "S02033": ("MAT_REMAINS", ""), "S00792": ("MAT_REMAINS", ""), "S02043": ("MAT_SED|HS_FAM_TEPHRA", ""), "S01968": ("MAT_REMAINS", ""),
}


def main():
    rows = list(csv.DictReader(open(os.path.join(HERE, "gold_sample.csv"), encoding="utf-8")))
    missing = [r["id"] for r in rows if r["id"] not in LABELS]
    extra = [k for k in LABELS if k not in {r["id"] for r in rows}]
    assert not missing and not extra, (missing, extra)
    with open(os.path.join(HERE, "gold_labels.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "split", "source", "column", "field_hint", "raw", "gold_codes", "note"])
        for r in rows:
            g, note = LABELS[r["id"]]
            w.writerow([r["id"], r["split"], r["source"], r["column"], r["field_hint"], r["raw"], g, note])
    print("labelled", len(rows))


if __name__ == "__main__":
    main()

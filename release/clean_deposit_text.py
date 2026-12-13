"""Clean the working notes out of the text of a PROBE deposit (2026-12-12).

The values, codes, identifiers and numbers are not touched. Only free-text columns written by PROBE itself (notes, QC notes,
reasons, evidence, definitions, licence notes, messages) are rewritten, by fixed rules:
  - "PI" (the first author acting as principal investigator) becomes "the authors" / "authors' decision";
  - "PI to confirm", "pending PI decision" and similar markers of an open question that the paper has since settled
    (the location-radius conventions of Sect. 3.4) are removed;
  - references to internal working files (outgoing/..., *.md reports, briefs, laptop paths) are removed;
  - working-process words (coordinator, agent N, schema agent, round-N item codes such as R9-12 / P3-04 / SC) become
    plain words or go.
Source text quoted as given (columns *_as_given, value_*, citation, title, name ...) is never changed: "PI" there is, for
example, the plasticity index.

    python release/clean_deposit_text.py check TEXT      # show the rewrite of one string
    used as a module: clean(text) -> text; NOTE_COLUMNS
"""
import re
import sys

# columns written by PROBE (never source text); a column is cleaned when its name is in this set
NOTE_COLUMNS = {
    "note", "qc_note", "status_note", "digitisation_note", "existence_evidence", "ice_genesis_note", "licence_note",
    "message", "definition", "description", "reason", "scope_evidence", "evidence", "kind", "implementation", "decision",
    "topic", "record", "fix", "group", "document", "text", "where", "comment", "field_definition", "value_note",
    "scope_note", "rule_note", "basis_note", "explanation", "source_ref", "notes", "provenance", "status",
    "most_common_message", "pattern", "summary", "caveat", "how", "why", "derivation", "normalisation", "what_it_does",
}
NEVER = re.compile(r"_as_given$|^value|^citation$|^title$|^name$|^label$|^authors?$|^doi$|^url$")

R = []   # (compiled pattern, replacement) in order


def rule(p, r, flags=0, generic=False):
    """generic=True: the pattern could match source text (e.g. 'PI' = plasticity index, 'SC' = USCS clayey sand), so it
    runs only on the note columns that PROBE writes; the other rules are dated or unambiguous and run on every text."""
    R.append((re.compile(p, flags), r, generic))


D = r"\d{4}-\d{2}-\d{2}"
# ---- whole-cell names of unpublished working files (S06g record, S07h document) -> what they are -----------------------
rule(r"^outgoing/pi_checks/PI_decisions_r6_2026-10-29\.md$", "decision record of 29 October 2026")
rule(r"^outgoing/audit/agentic/BRIEF_FIX_SC\.md$", "fix instructions of the source-complete review")
rule(r"^outgoing/audit/agentic/BRIEF_SC\.md$", "instructions of the source-complete review")
rule(r"^outgoing/audit/agentic/AUDIT_REPORT_R(\d)\.md$", r"report of verification round \1")
rule(r"^outgoing/PI_checks_2026-10-22\.md$", "checks of 22 October 2026")
rule(r"^(?:round\d_fixlist|FIXES_\w+)\.md$", "fix list")
rule(r"^AUDIT_REPORT\w*\.md$", "audit report")
rule(r"^fixes_r\d/([A-Z])\.md$", r"fix report, group \1")
rule(r"^fixes_r\d/(\w+)\.md$", r"fix report, \1")
rule(r"^reports/fix_([A-Z])_(\w+)\.md$", r"fix report \1 (\2)")
rule(r"^fixes_sc/CROSS\.md$", "fix report, cross-source")
rule(r"^fixes_sc/LIT_EXTRACT\.md$", "fix report, literature extraction")
rule(r"^fixes_sc/(\w+)\.md$", r"fix report, \1")
# ---- licence notes with a settled question (stated as what PROBE does) ------------------------------------------------
rule(r"the PI should confirm which governs redistribution\.",
     "PROBE applies the Open Government Licence - Canada 2.0 stated by the publication records.")
rule(r"treat as internal until the PI has checked it with IIASA \(RELEASE GATE\)\.",
     "the values of this source are withheld from the release; its samples are listed as metadata.")
rule(r"\(brief \((\w+) family\)\)", r"(PROBE, \1 family)")
# ---- internal files and paths (unpublished working documents) -------------------------------------------------------
rule(r"\s*\((?:see )?(?:outgoing|_backups)/[^()]*\)", "")
rule(r"(?:outgoing|_backups)/[^\s,;)\]]+", "")
rule(r"\s*\((?:[\w./-]*/)?(?:BRIEF|AUDIT_REPORT|FIXES|PI_decisions|PI_checks|round\d_fixlist)[\w./-]*\.md[^()]*\)", "")
rule(r"(?:[\w./-]*/)?(?:BRIEF|AUDIT_REPORT|FIXES|PI_decisions|PI_checks|round\d_fixlist)[\w./-]*\.md", "")
rule(r"\s*-?\s*laptop only, NOT synced", "")
rule(r"\s*\(summary saved by coordinator\)", "")
rule(r"\s*\(passed to agent [A-Z0-9]+\)", "")
rule(r"\s*\(agent \d+ owns genetic ice types\)", "")
rule(r"\bfor the coordinator / PI\b", "for the authors")
# the coordinator was the main session of the coding assistant (Sect. 3.7 of the paper): its scope proposals were
# accepted by the first author (decision of the authors, 12 December 2026)
rule(r"\blisted by the coordinator\b", "listed by the coding assistant")
rule(r"(\d{4}-\d{2}-\d{2}) coordinator:", r"\1, proposed by the coding assistant and accepted by the first author:")
rule(r"(\d{4}-\d{2}-\d{2}) coordinator \(", r"\1, proposed by the coding assistant and accepted by the first author (")
rule(r"\(coordinator,? (\d{4}-\d{2}-\d{2})", r"(coding assistant, \1")
rule(r", coordinator\)", ", coding assistant)")
rule(r"\bcoordinator (correction|follow-up)\b", r"coding-assistant \1")
rule(r"\bthe coordinator's\b", "the coding assistant's")
rule(r"\bthe coordinator\b", "the coding assistant")
# ---- open-question markers settled by the paper ----------------------------------------------------------------------
rule(r"\s*\(convention, PI to confirm\)", " (convention)")
rule(r"\s*\(PI to confirm\)", "")
rule(r",\s*PI to confirm\b", "")
rule(r"\s*-\s*PI to confirm\b", "")
rule(r";\s*PI to confirm\b", "")
rule(r"\bPI to confirm:\s*", "")
rule(r"\bPI to confirm\b", "")
rule(r"is a CONVENTION pending PI decision", "is a convention")
rule(r"\s*-\s*schema agent to resolve", "")
rule(r"schema agent's class-default", "the class default of")
rule(r"\s*\(schema agent\)", "")
rule(r"\bschema agent\b", "schema")
# ---- decisions of the PI -> of the authors ---------------------------------------------------------------------------
rule(r"\bPI decisions\b", "decisions of the authors")
rule(r"\bPI (D\d\d\w?|R\d\d)\b", r"decision \1", generic=True)
rule(r"\bPI may review\b", "for review by the authors")
rule(r"\bPI question\b", "question for the authors")
rule(r"\bPI rule\b", "rule of the authors")
rule(r"\bthe PI keeps\b", "the authors keep")
rule(r"\bPI N-N-N\b", "decision of the authors", generic=True)
rule(r"\bPI \(option (\w+)\)", r"authors (option \1)")
rule(r";?\s*PI d\w*$", "", generic=True)
rule(r"\s*\(SC N-N-N\)", "", generic=True)
rule(r"\(SC, convention\)", "(convention)", generic=True)
rule(r"\(audit R(\d+), P\d-\d\d, (" + D + r")\)", r"(verification round \1, \2)")
rule(r"\bR(\d+) fix agent ([A-Z])\b", r"Round \1 fix group \2")
rule(r"\s*\(agent, (" + D + r")\)", r" (\1)")
rule(r"\bthe (\w+) agent's (?:\d\d:\d\d )?edit\b", r"an edit of the \1 loader")
rule(r"\bfor the units agent\b", "for the units step")
rule(r"\bregression from SC\b", "regression from the source-complete review", generic=True)
rule(r"\bG\. Hugelius / PI (" + D + ")", r"G. Hugelius and H. Lantuit, \1")
rule(r"\bG\. Hugelius, PI (" + D + ")", r"G. Hugelius and H. Lantuit, \1")
rule(r"\bPI decision\b", "authors' decision")
rule(r"\bpi decision\b", "authors' decision")
rule(r"\bby PI decision\b", "by decision of the authors")
rule(r"\(PI request\)", "(authors' request)")
rule(r"\bPI request\b", "authors' request")
rule(r"\bPI scope page\b", "scope review of the authors")
rule(r"\bPI found the\b", "the authors located the")
rule(r"\bPI column check\b", "column check")
rule(r"\bPI check\b", "authors' check")
rule(r"\bscope question for the PI\b", "scope question for the authors")
rule(r"\bthe PI should confirm\b", "the authors are to confirm")
rule(r"\buntil the PI has checked\b", "until the authors have checked")
rule(r"\bread by the PI\b", "read by the authors")
rule(r"\bthe PI\b", "the authors", generic=True)
rule(r"\bfor the PI\b", "for the authors", generic=True)
rule(r"\bPI \((" + D + ")", r"decision of the authors (\1")
rule(r"\bPI (" + D + r"(?:/\d{2})?)", r"decision of the authors, \1")
rule(r"(" + D + r") PI\b", r"\1 authors")
rule(r"\bPI ([A-I]), (" + D + ")", r"authors' decision \1, \2")
rule(r"\bPI ([A-I])\b", r"authors' decision \1", generic=True)
rule(r"\bPI:\s*", "authors: ", generic=True)
rule(r"\(PI\)", "(authors)", generic=True)
rule(r"\bPI\b(?=\s*[|;,)]|$)", "authors", generic=True)
# ---- working-round item codes ----------------------------------------------------------------------------------------
rule(r"\s*\(SC (" + D + r")\)", r" (source-complete review, \1)")
rule(r"\bSC (" + D + ")", r"source-complete review, \1")
rule(r"\s*\(SC 20\d\d-[\d-]*$", "")                     # a note cut off inside its "(SC date)" tag
rule(r"round-(\d+) audit R\d+-\d+(?:/R\d+-\d+)*", r"verification round \1")
rule(r"\(audit (?:R|P)\d+(?:-\d+)?(?:, [^()]*)?\):", "(verification):")
rule(r"\(audit (?:R|P)\d+-\d+\)", "(verification)")
rule(r"\baudit (?:R|P)\d+-\d+\b", "verification")
rule(r"\bR(\d+) refined (" + D + ")", r"refined in verification round \1, \2")
rule(r"^PROVISIONAL(?: " + D + r")? \((?:audit|verification)[^()]*\):\s*", "")
rule(r"^PROVISIONAL \(audit " + D + r"\):\s*", "")
rule(r"\(R(\d+) (" + D + r")\)", r"(verification round \1, \2)")
rule(r"\s*\(R\d-\d\d(?:/R?\d-\d\d)*\)", "", generic=True)
rule(r"\s*\(R\d, P\d-\d\d\)", "", generic=True)
rule(r"\s*\(audit R\d\)", "", generic=True)
rule(r"\s*\(R\d\)", "", generic=True)
rule(r",? R\d,? P\d-\d\d\)", ")", generic=True)
rule(r"\(R\d-\d\d\) ", "", generic=True)
rule(r";\s*R\d-\d\d\)", ")")
rule(r"\s*\(audit R\d+(?:-\d+)?\)", "")
rule(r"person \(agent [\w-]+\):\s*", "")
rule(r"\s*\(agent [\w-]+\)", "")
rule(r"(" + D + r") audit R\d \(P\d-\d\d\):", r"\1:", generic=True)
rule(r"\(PI checked ", "(the authors checked ")
rule(r",? PI to con\w*\)", ")", generic=True)
rule(r"(" + D + r") audit R(\d)(?: \(\[packet\][^()]*\))?:", r"\1, verification round \2:")
rule(r"\(audit R(\d), ", r"(verification round \1, ")
rule(r"\bneeds a coordinator decision\b", "needs a decision")
rule(r"\(coordinator may add one\)", "(may be added)")
rule(r": coordinator\b", ": coding assistant")
rule(r"\bcoordinator\b", "coding assistant")
# ---- tidy: only on text that a rule above changed ------------------------------------------------------------------
T = []


def tidy(p, r, flags=0, generic=False):
    """generic=True: may touch spacing anywhere in the text, so only in PROBE's own note columns"""
    T.append((re.compile(p, flags), r, generic))


tidy(r"\s\(\s*\)", "")
tidy(r"\(\s*;\s*", "(")
tidy(r"\s*;\s*\)", ")")
tidy(r"[ \t]{2,}", " ", generic=True)
tidy(r"[ \t]+([,;)])", r"\1", generic=True)
tidy(r"authors' decision decision", "authors' decision")
tidy(r"\bthe authors' authors\b", "the authors")


def clean(s, generic=True):
    if not isinstance(s, str) or not s:
        return s
    t = s
    for p, r, g in R:
        if g and not generic:
            continue
        t = p.sub(r, t)
    if t == s:
        return s
    for p, r, g in T:
        if g and not generic:
            continue
        t = p.sub(r, t)
    return t.strip() if s == s.strip() else t


SKIP = {"citation", "title", "name", "authors", "author", "doi", "url", "geom", "source_id", "sample_id", "label", "code", "slot", "id"}


def mode(col):
    """'generic' for PROBE's own note columns, 'safe' for every other text column (source text as given included),
    None for columns never touched (bibliographic fields, identifiers)."""
    c = col.lower()
    if c in SKIP or c.endswith(("_id", "_code")):
        return None
    return "generic" if c in NOTE_COLUMNS and not NEVER.search(c) else "safe"


def cleanable(col):
    return mode(col) == "generic"


if __name__ == "__main__":
    if sys.argv[1] == "check":
        print(clean(" ".join(sys.argv[2:])))

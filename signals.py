"""Rules-only reading of the recorded documents: the verdict strip and the ranked key documents.

Every line is built from fields of a record (document type, amount, party name, registry name).
When an input is missing, the line says what is missing instead of guessing.
"""

import re

MORTGAGE_CLASS = "MORTGAGES & INSTRUMENTS"   # ACRIS class_code_description
ASSIGNMENT_TYPES = {"ASST", "AL&R", "AALR"}  # assignment of mortgage, of leases and rents, of an AL&R
LEASES_AND_RENTS = "AL&R"
MORTGAGE_TYPES = {"MTGE", "M&CON", "CMTG", "SMTG", "CORRM"}
TERMINATION_TYPES = {"TL&R", "CALR", "TERA", "TERL", "TERM", "TOLCC", "TERDECL", "TERT"}
ASSIGNEE_SLOT = "2"                          # party 2 is the assignee on every assignment type above

TERMINATION_OF_RENTS = {"TL&R", "CALR"}      # termination / cancellation of an assignment of leases and rents

# Assignee name patterns, matched against the party name as recorded (uppercased, punctuation removed).
# (level, kind, display name, short name, pattern). A display of None means "use the recorded name".
GOVERNMENT_ASSIGNEES = (
    ("federal", "federal GSE", "Freddie Mac", "Freddie Mac", r"\bFEDERAL HOME LOAN MORTGAGE CORP|\bFREDDIE MAC\b"),
    ("federal", "federal GSE", "Fannie Mae", "Fannie Mae", r"\bFEDERAL NATIONAL MORTGAGE ASSOC|\bFANNIE MAE\b"),
    ("federal", "federal agency", "Ginnie Mae", "Ginnie Mae", r"\bGOVERNMENT NATIONAL MORTGAGE ASSOC|\bGINNIE MAE\b"),
    ("federal", "federal agency", "U.S. Department of Housing and Urban Development", "HUD",
     r"\bHOUSING AND URBAN DEVELOPMENT\b|\bSECRETARY OF HOUSING\b"),
    ("federal", "federal agency", "Federal Housing Administration", "FHA", r"\bFEDERAL HOUSING (?:ADMINISTRATION|COMMISSIONER)\b"),
    ("federal", "federal agency", "U.S. Small Business Administration", "SBA", r"\bSMALL BUSINESS ADMINISTRATION\b"),
    ("federal", "federal agency", "Federal Deposit Insurance Corporation", "FDIC", r"\bFEDERAL DEPOSIT INSURANCE CORP"),
    ("federal", "federal agency", "U.S. Department of Agriculture", "USDA", r"\bDEPARTMENT OF AGRICULTURE\b|\bRURAL HOUSING SERVICE\b"),
    ("federal", "federal agency", "United States of America", "federal", r"^UNITED STATES OF AMERICA\b"),
    ("state", "NY State agency", None, "NY State", r"\bNEW YORK STATE HOUSING FINANCE AGENCY\b|\bSTATE OF NEW YORK MORTGAGE AGENCY\b"
                                                r"|\bNEW YORK STATE URBAN DEVELOPMENT\b|\bPEOPLE OF THE STATE OF NEW YORK\b"
                                                r"|\bHOMES AND COMMUNITY RENEWAL\b|\bDORMITORY AUTHORITY\b"),
    ("city", "NYC agency", None, "NYC", r"\bNEW YORK CITY HOUSING DEVELOPMENT CORP|\bHOUSING PRESERVATION AND DEVELOPMENT\b"
                                       r"|\bNEW YORK CITY INDUSTRIAL DEVELOPMENT AGENCY\b|\bNEW YORK CITY HOUSING AUTHORITY\b"
                                       r"|^(?:THE )?CITY OF NEW YORK\b"),
)


def name_form(name):
    return " ".join(re.findall(r"[A-Z0-9]+", (name or "").upper()))


def government_assignee(document):
    """The first assignee on the government list, as {level, kind, name, short, recorded}, else None."""
    if document.get("doc_type") not in ASSIGNMENT_TYPES:
        return None
    for name in (document.get("party_slots") or {}).get(ASSIGNEE_SLOT, []):
        for level, kind, display, short, pattern in GOVERNMENT_ASSIGNEES:
            if re.search(pattern, name_form(name)):
                return {"level": level, "kind": kind, "name": display or name, "short": short, "recorded": name}
    return None


KEEP_UPPER = {"LLC", "LLP", "LP", "PLLC", "INC", "NA", "FSB", "USA", "US", "NY", "NYC", "II", "III", "IV"}


def display_name(name):
    """A recorded party name in title case, keeping entity abbreviations upper case."""
    def keep(word):
        core = word.strip(".,").upper()
        return core in KEEP_UPPER or (core.isalpha() and not re.search(r"[AEIOUY]", core))  # HSBC, NYC, FSB
    return " ".join(word if keep(word) else word.title() for word in name.split())


def article(word):
    """'an' before a vowel sound, including spelled-out abbreviations such as SBA, FHA or NYC."""
    spelled = word.isupper() and len(word) <= 5
    return "an" if word[0] in ("AEFHILMNORSX" if spelled else "AEIOU") else "a"


def amount(document):
    try:
        return float(document.get("document_amt") or 0)
    except ValueError:
        return 0.0


def recorded(document):
    return (document.get("recorded_datetime") or "")[:10] or "date not recorded"


def cite(document):
    return f"CRFN {document.get('crfn') or document['document_id']}, recorded {recorded(document)}"


def money(value):
    return f"${value:,.0f}"


def mortgage_line(owner, evidence, attempted=False):
    if not owner:
        if attempted:
            return "Mortgage instruments: no tax lot was resolved for this address, so ACRIS was not searched."
        return "Mortgage instruments: no tax lot yet. Enter an address to search ACRIS."
    lot = owner["parcel_id"]
    if evidence is None or evidence.documents is None:
        reason = evidence.acris_error if evidence and evidence.acris_error else "the ACRIS lookup did not run"
        return f"Mortgage instruments: not available for tax lot {lot} ({reason})."
    total = len(evidence.documents)
    if evidence.doc_types_error:
        return (f"Mortgage instruments: {total} records are indexed to tax lot {lot}, but the document-type "
                f"table did not load, so they could not be classed ({evidence.doc_types_error}).")
    instruments = sum(d.get("doc_class") == MORTGAGE_CLASS for d in evidence.documents)
    head = f"{instruments} of the {total} records indexed to tax lot {lot} are mortgage or assignment instruments."
    assignments = [d for d in evidence.documents if d.get("doc_type") in ASSIGNMENT_TYPES]
    if not assignments:
        return head + " None is an assignment, so there is no assignee to check."
    if evidence.parties_error:
        return head + f" Assignee names did not load, so the federal check could not run ({evidence.parties_error})."
    found = {}
    for document in assignments:
        hit = government_assignee(document)
        if hit and hit["level"] == "federal" and hit["name"] not in found.setdefault(hit["kind"], []):
            found[hit["kind"]].append(hit["name"])
    if not found:
        return head + f" No assignee on the {len(assignments)} assignments matches this app's list of federal names."
    parts = [f"Assigned to a {kind}: yes, {', '.join(names)}." for kind, names in found.items()]
    return head + " " + " ".join(parts)


def leases_line(owner, evidence, attempted=False):
    if not owner:
        return f"Assignment of leases and rents: {'no tax lot was resolved' if attempted else 'no tax lot yet'}."
    if evidence is None or evidence.documents is None:
        return "Assignment of leases and rents: ACRIS documents not available for this tax lot."
    rents = [d for d in evidence.documents if d.get("doc_type") == LEASES_AND_RENTS]
    if not rents:
        return "Assignment of leases and rents: none is indexed to this tax lot."
    priced = [d for d in rents if amount(d) > 0]
    if not priced:
        return f"Assignment of leases and rents: {len(rents)} recorded, none lists an amount."
    largest = max(priced, key=lambda d: (amount(d), recorded(d)))
    assignees = (largest.get("party_slots") or {}).get(ASSIGNEE_SLOT) or []
    to = f", assigned to {'; '.join(map(display_name, assignees))}" if assignees else ", assignee not listed"
    return f"Largest assignment of leases and rents: {money(amount(largest))}, {cite(largest)}{to}."


def entity_line(owner, evidence, candidate_name, attempted=False):
    if not owner:
        return f"Legal entity name: {'no owner was resolved, so the NY registry was not searched' if attempted else 'no owner yet'}."
    if not candidate_name:
        return "Legal entity name: the city record has no usable owner name to look up in the NY registry."
    if evidence is None:
        return "Legal entity name: the NY registry lookup did not run."
    if evidence.state_error:
        return f"Legal entity name: NY registry lookup failed ({evidence.state_error})."
    if evidence.registration:
        filed = (evidence.registration.get("initial_dos_filing_date") or "")[:10] or "filing date not listed"
        return f"Legal entity name: {evidence.registration['current_entity_name']} (NY registry, filed {filed}). UNVERIFIED."
    leads = f" {len(evidence.state_candidates)} similar names listed below." if evidence.state_candidates else ""
    return f"Legal entity name: no NY registry name matches \"{candidate_name.rstrip('. ')}\".{leads}"


def termination_line(owner, evidence, attempted=False):
    """The most recent termination of an assignment of leases and rents, linked to the assignment it ends
    through the ACRIS references table, plus any government assignment recorded the same day."""
    if not owner:
        return f"Termination of leases and rents: {'no tax lot was resolved' if attempted else 'no tax lot yet'}."
    if evidence is None or evidence.documents is None:
        return "Termination of leases and rents: ACRIS documents not available for this tax lot."
    terminations = sorted((d for d in evidence.documents if d.get("doc_type") in TERMINATION_OF_RENTS),
                          key=recorded, reverse=True)
    if not terminations:
        return "Termination of leases and rents: none is indexed to this tax lot."
    end = terminations[0]
    when = recorded(end)
    if evidence.references_error:
        return (f"A termination of an assignment of leases and rents was recorded {when} ({cite(end)}). The ACRIS "
                f"references table did not load, so the assignment it ends is not identified ({evidence.references_error}).")
    by_crfn = {d.get("crfn"): d for d in evidence.documents if d.get("crfn")}
    by_id = {d["document_id"]: d for d in evidence.documents}
    targets = [by_crfn.get(ref.get("crfn")) or by_id.get(ref.get("document_id")) for ref in end.get("references") or []]
    targets = [d for d in targets if d and d.get("doc_type") in {LEASES_AND_RENTS, "AALR"}]
    if targets:
        ended = targets[0]
        to = (ended.get("party_slots") or {}).get(ASSIGNEE_SLOT) or []
        size = f"{money(amount(ended))} " if amount(ended) > 0 else ""
        line = (f"A {size}assignment of leases and rents to {'; '.join(map(display_name, to)) or 'an unlisted assignee'}, "
                f"recorded {recorded(ended)}, was terminated by a filing recorded {when}")
    elif end.get("references"):
        refs = ", ".join(ref.get("crfn") or ref.get("document_id") for ref in end["references"])
        line = (f"A termination of an assignment of leases and rents was recorded {when}, referencing {refs}, "
                f"which is not an assignment of leases and rents indexed to this tax lot")
    else:
        line = (f"A termination of an assignment of leases and rents was recorded {when} ({cite(end)}). ACRIS lists "
                f"no reference to the assignment it ends")
    same_day = sorted({hit["short"] for d in evidence.documents if recorded(d) == when and d is not end
                       and (hit := government_assignee(d))})
    if same_day:
        line += f", the same date {article(same_day[0])} {' and '.join(same_day)} assignment was recorded"
    return line + "."


def verdict(owner, evidence, candidate_name, attempted=False):
    return [mortgage_line(owner, evidence, attempted), leases_line(owner, evidence, attempted),
            entity_line(owner, evidence, candidate_name, attempted), termination_line(owner, evidence, attempted)]


def key_documents(documents, limit=4):
    """Up to four documents. Ranked categories: assignments to a government entity, assignments of leases
    and rents, the largest mortgage, terminations. The top document of each category is taken first, so
    one busy category cannot crowd out the others; leftover slots are filled in the same rank order."""
    by_amount = sorted(documents, key=lambda d: (amount(d), recorded(d)), reverse=True)
    by_date = sorted(documents, key=recorded, reverse=True)
    categories = [
        [(d, f"Assignment to a government entity: {hit['name']} ({hit['kind']})")
         for d in by_date if (hit := government_assignee(d))],
        [(d, "Assignment of leases and rents") for d in by_amount if d.get("doc_type") == LEASES_AND_RENTS],
        [(d, "Largest recorded mortgage") for d in by_amount if d.get("doc_type") in MORTGAGE_TYPES][:1],
        [(d, "Termination") for d in by_date if d.get("doc_type") in TERMINATION_TYPES],
    ]
    picked, seen = [], set()

    def take(document, reason):
        if len(picked) < limit and document["document_id"] not in seen:
            seen.add(document["document_id"])
            picked.append({**document, "rank_reason": reason})

    for category in categories:
        if category:
            take(*category[0])
    for category in categories:
        for entry in category[1:]:
            take(*entry)
    rank_of = {entry[0]["document_id"]: rank for rank, category in enumerate(categories) for entry in category}
    picked.sort(key=lambda d: rank_of[d["document_id"]])
    return picked

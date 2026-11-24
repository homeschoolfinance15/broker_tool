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

# Assignee name patterns, matched against the party name as recorded (uppercased, punctuation removed).
GOVERNMENT_ASSIGNEES = (
    ("federal", "federal GSE (Freddie Mac)", r"\bFEDERAL HOME LOAN MORTGAGE CORP|\bFREDDIE MAC\b"),
    ("federal", "federal GSE (Fannie Mae)", r"\bFEDERAL NATIONAL MORTGAGE ASSOC|\bFANNIE MAE\b"),
    ("federal", "federal agency (Ginnie Mae)", r"\bGOVERNMENT NATIONAL MORTGAGE ASSOC|\bGINNIE MAE\b"),
    ("federal", "federal agency (HUD)", r"\bHOUSING AND URBAN DEVELOPMENT\b|\bSECRETARY OF HOUSING\b"),
    ("federal", "federal agency (FHA)", r"\bFEDERAL HOUSING (?:ADMINISTRATION|COMMISSIONER)\b"),
    ("federal", "federal agency (SBA)", r"\bSMALL BUSINESS ADMINISTRATION\b"),
    ("federal", "federal agency (FDIC)", r"\bFEDERAL DEPOSIT INSURANCE CORP"),
    ("federal", "federal agency (USDA)", r"\bDEPARTMENT OF AGRICULTURE\b|\bRURAL HOUSING SERVICE\b"),
    ("federal", "federal government", r"^UNITED STATES OF AMERICA\b"),
    ("state", "NY State agency", r"\bNEW YORK STATE HOUSING FINANCE AGENCY\b|\bSTATE OF NEW YORK MORTGAGE AGENCY\b"
                                 r"|\bNEW YORK STATE URBAN DEVELOPMENT\b|\bPEOPLE OF THE STATE OF NEW YORK\b"
                                 r"|\bHOMES AND COMMUNITY RENEWAL\b|\bDORMITORY AUTHORITY\b"),
    ("city", "NYC agency", r"\bNEW YORK CITY HOUSING DEVELOPMENT CORP|\bHOUSING PRESERVATION AND DEVELOPMENT\b"
                           r"|\bNEW YORK CITY INDUSTRIAL DEVELOPMENT AGENCY\b|\bNEW YORK CITY HOUSING AUTHORITY\b"
                           r"|^(?:THE )?CITY OF NEW YORK\b"),
)


def name_form(name):
    return " ".join(re.findall(r"[A-Z0-9]+", (name or "").upper()))


def government_assignee(document):
    """(level, label, recorded name) for the first assignee on the government list, else None."""
    if document.get("doc_type") not in ASSIGNMENT_TYPES:
        return None
    for name in (document.get("party_slots") or {}).get(ASSIGNEE_SLOT, []):
        for level, label, pattern in GOVERNMENT_ASSIGNEES:
            if re.search(pattern, name_form(name)):
                return level, label, name
    return None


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
    instruments = [d for d in evidence.documents if d.get("doc_class") == MORTGAGE_CLASS]
    if evidence.doc_types_error:
        return (f"Mortgage instruments: {len(evidence.documents)} ACRIS documents found for tax lot {lot}, but the "
                f"document-type table did not load, so they could not be classed ({evidence.doc_types_error}).")
    noun = "instrument is" if len(instruments) == 1 else "instruments are"
    head = f"{len(instruments)} recorded mortgage and assignment {noun} indexed to tax lot {lot}."
    assignments = [d for d in evidence.documents if d.get("doc_type") in ASSIGNMENT_TYPES]
    if not assignments:
        return head + " None is an assignment, so no assignee to check."
    if evidence.parties_error:
        return head + f" Assignee names did not load, so the federal check could not run ({evidence.parties_error})."
    federal = [(d, hit) for d in assignments if (hit := government_assignee(d)) and hit[0] == "federal"]
    if not federal:
        return head + f" No assignee on the {len(assignments)} assignment(s) matches the federal agency or GSE list."
    document, (_, label, name) = federal[0]
    more = f" (+{len(federal) - 1} more)" if len(federal) > 1 else ""
    return head + f" Assigned to a federal agency or GSE: yes. {name}, {label}, {cite(document)}{more}."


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
    to = f", assigned to {'; '.join(assignees)}" if assignees else ", assignee not listed"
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


def verdict(owner, evidence, candidate_name, attempted=False):
    return [mortgage_line(owner, evidence, attempted), leases_line(owner, evidence, attempted),
            entity_line(owner, evidence, candidate_name, attempted)]


def key_documents(documents, limit=4):
    """Up to four documents. Ranked categories: assignments to a government entity, assignments of leases
    and rents, the largest mortgage, terminations. The top document of each category is taken first, so
    one busy category cannot crowd out the others; leftover slots are filled in the same rank order."""
    by_amount = sorted(documents, key=lambda d: (amount(d), recorded(d)), reverse=True)
    by_date = sorted(documents, key=recorded, reverse=True)
    categories = [
        [(d, f"Assignment to a government entity: {hit[1]}") for d in by_date if (hit := government_assignee(d))],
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

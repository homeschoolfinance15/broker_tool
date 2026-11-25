"""Free city and state records that can corroborate a parcel owner."""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import requests

CITY = "https://data.cityofnewyork.us/resource/"
STATE = "https://data.ny.gov/resource/n9v6-gdp6.json"
DOS_FIELDS = ("dos_id,current_entity_name,entity_type,jurisdiction,initial_dos_filing_date,"
              "chairman_name,registered_agent_name,location_address_1,location_city,location_state,location_zip")
MISSING_OWNER_NAMES = {"", "UNAVAILABLE OWNER", "OWNER UNAVAILABLE", "UNKNOWN OWNER", "OWNER UNKNOWN",
                       "NO OWNER", "NOT AVAILABLE", "N/A", "UNKNOWN"}


class RecordsError(Exception):
    pass


@dataclass
class Evidence:
    registration: dict | None = None
    state_candidates: list = field(default_factory=list)
    documents: list | None = None
    owner_documents: list | None = None
    filings: list | None = None
    errors: list = field(default_factory=list)
    acris_error: str | None = None
    parties_error: str | None = None
    doc_types_error: str | None = None
    state_error: str | None = None
    references_error: str | None = None


def literal(value):
    return "'" + value.replace("'", "''") + "'"


def name_key(value):
    return " ".join(value.upper().split()).rstrip(". ")


def owner_search_name(value):
    return value if name_key(value or "") not in MISSING_OWNER_NAMES else None


def state_records(owner):
    name = owner["legal_name"].upper().strip()
    if not name:
        return None, []
    # Limit prefix expansion to punctuation variants of a full name or a condo-specific lead.
    prefix = name.rstrip(" .,")
    if " CONDO " in name:
        prefix = name.split(" CONDO ", 1)[0]
    if len(prefix) < 4:
        prefix = name
    found = rows(STATE, **{"$where": f"starts_with(current_entity_name,{literal(prefix)})",
                           "$select": DOS_FIELDS, "$order": "current_entity_name,dos_id", "$limit": 12})
    exact = [row for row in found if name_key(row.get("current_entity_name") or "") == name_key(name)]
    if len(exact) == 1:
        return exact[0], []
    return None, found


def parcel_filter(bbl):
    borough, block, lot = int(bbl[0]), int(bbl[1:6]), int(bbl[6:])
    return f"borough={borough} AND block={block} AND lot={lot}"


def document_filter(ids):
    return "document_id in (" + ",".join(map(literal, ids)) + ")"


CONTROL_CODES = CITY + "7isb-wh4c.json"
REFERENCES = CITY + "pwkr-dpni.json"
REFERENCED_TYPES = {"TL&R", "CALR"}  # terminations whose referenced document is shown in the verdict
BATCH = 100
_doc_types = {}


def rows(url, timeout=15, **params):
    try:
        response = requests.get(url, params=params, timeout=timeout, allow_redirects=False)
        if response.status_code in {429, 502, 503, 504}:
            time.sleep(0.5)
            response = requests.get(url, params=params, timeout=timeout, allow_redirects=False)
        if response.status_code != 200:
            raise RecordsError(f"HTTP {response.status_code}")
        data = response.json()
    except requests.RequestException as exc:
        raise RecordsError(type(exc).__name__) from exc
    except ValueError as exc:
        raise RecordsError("Invalid JSON response") from exc
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise RecordsError("Unexpected response format")
    return data


def all_rows(url, page=1000, **params):
    """Page through a SODA query until the source runs out of rows."""
    found, offset = [], 0
    while True:
        batch = rows(url, **params, **{"$limit": page, "$offset": offset})
        found += batch
        if len(batch) < page:
            return found
        offset += page


def doc_types():
    """ACRIS document-type names and the role label for each party slot (1, 2, 3)."""
    if not _doc_types:
        for row in all_rows(CONTROL_CODES, **{"$select": "doc__type,doc__type_description,class_code_description,"
                                                         "party1_type,party2_type,party3_type",
                                              "$order": "doc__type"}):
            _doc_types[row.get("doc__type")] = row
    return _doc_types


def document_details(ids):
    found = []
    for start in range(0, len(ids), BATCH):
        found += rows(CITY + "bnx9-e6tj.json", **{
            "$where": document_filter(ids[start:start + BATCH]),
            "$select": "document_id,doc_type,crfn,document_date,recorded_datetime,document_amt,percent_trans",
            "$limit": BATCH,
        })
    return found


def document_parties(ids):
    found = []
    for start in range(0, len(ids), BATCH):
        found += all_rows(CITY + "636b-3b5g.json", **{
            "$where": document_filter(ids[start:start + BATCH]),
            "$select": "document_id,party_type,name,address_1,address_2,city,state,zip",
            "$order": "document_id,party_type,name",
        })
    return found


def land_records(bbl):
    """Every ACRIS document indexed to the tax lot, newest first, with each party and its role."""
    legals = all_rows(CITY + "8h5j-fqxa.json", **{"$where": parcel_filter(bbl), "$select": "document_id",
                                                   "$order": "document_id"})
    ids = sorted({row["document_id"] for row in legals if row.get("document_id")})
    if not ids:
        return [], {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        master = pool.submit(document_details, ids)
        parties = pool.submit(document_parties, ids)
        codes = pool.submit(doc_types)
        documents = master.result()
        problems = {}
        try:
            names = parties.result()
        except RecordsError as exc:
            names = []
            problems["parties"] = str(exc)
        try:
            types = codes.result()
        except RecordsError as exc:
            types = {}
            problems["doc_types"] = str(exc)
    by_document = {}
    for party in names:
        by_document.setdefault(party.get("document_id"), []).append(party)
    for document in documents:
        info = types.get(document.get("doc_type")) or {}
        document["doc_type_description"] = info.get("doc__type_description") or document.get("doc_type")
        document["doc_class"] = info.get("class_code_description")
        roles, slots = {}, {}
        for party in by_document.get(document["document_id"], []):
            slot = party.get("party_type") or "?"
            if (party.get("name") or "").strip():
                slots.setdefault(slot, []).append(" ".join(party["name"].split()))
            label = (info.get(f"party{slot}_type") or f"Party {slot}").title()
            entry = {key: " ".join(party[key].split()) for key in
                     ("name", "address_1", "address_2", "city", "state", "zip") if (party.get(key) or "").strip()}
            if entry.get("name") and entry not in roles.setdefault(label, []):
                roles[label].append(entry)
        document["parties"] = roles
        document["party_slots"] = slots
    terminations = [d["document_id"] for d in documents if d.get("doc_type") in REFERENCED_TYPES]
    if terminations:
        try:
            links = {}
            for row in all_rows(REFERENCES, **{"$where": document_filter(terminations),
                                               "$select": "document_id,reference_by_crfn_,reference_by_doc_id",
                                               "$order": "document_id"}):
                ref = {"crfn": (row.get("reference_by_crfn_") or "").strip() or None,
                       "document_id": (row.get("reference_by_doc_id") or "").strip() or None}
                if ref["crfn"] or ref["document_id"]:
                    links.setdefault(row.get("document_id"), []).append(ref)
            for document in documents:
                if document["document_id"] in terminations:
                    document["references"] = links.get(document["document_id"], [])
        except RecordsError as exc:
            problems["references"] = str(exc)
    documents.sort(key=lambda row: (row.get("recorded_datetime") or "", row["document_id"]), reverse=True)
    return documents, problems


def owner_land_records(owner, bbl):
    variants = set()
    for key in ("recorded_name", "legal_name"):
        name = " ".join((owner_search_name(owner.get(key)) or "").upper().split())
        if name:
            variants.update((name, name.rstrip(" .")))
    if not variants:
        return [], None
    where = "name in (" + ",".join(map(literal, sorted(variants))) + ")"
    hits = rows(CITY + "636b-3b5g.json", **{
        "$where": where, "$select": "document_id,name", "$order": "document_id DESC", "$limit": 1000,
    })
    names = {}
    for hit in hits:
        if hit.get("document_id") and hit.get("name"):
            names.setdefault(hit["document_id"], set()).add(hit["name"])
    if not names:
        return [], None
    ids = list(names)
    with ThreadPoolExecutor(max_workers=2) as pool:
        master = pool.submit(document_details, ids)
        links = pool.submit(all_rows, CITY + "8h5j-fqxa.json", **{
            "$where": f"{parcel_filter(bbl)} AND {document_filter(ids)}", "$select": "document_id",
            "$order": "document_id",
        })
        documents = master.result()
        try:
            linked = {row.get("document_id") for row in links.result()}
            link_error = None
        except RecordsError as exc:
            linked = None
            link_error = f"NYC ACRIS parcel cross-check unavailable ({exc})."
    matching = [
        {**document, "matched_names": sorted(names[document["document_id"]]),
         "on_parcel": document["document_id"] in linked if linked is not None else None}
        for document in documents if document.get("document_id") in names
    ]
    matching.sort(key=lambda row: row.get("recorded_datetime") or "", reverse=True)
    return matching, link_error


def building_filings(bbl):
    return all_rows(CITY + "w9ak-ipjd.json", bbl=bbl, **{
        "$select": "job_filing_number,filing_date,filing_status,job_type,owner_s_business_name,"
                   "owner_first_name,owner_last_name",
        "$order": "filing_date DESC,job_filing_number",
    })


def collect(owner):
    bbl = str(owner.get("parcel_id") or "")
    valid_bbl = bool(re.fullmatch(r"[1-5][0-9]{9}", bbl))
    name = owner_search_name(owner.get("legal_name"))
    evidence = Evidence()
    if not valid_bbl:
        evidence.acris_error = "no usable tax-lot ID"
        evidence.errors.append("The city did not return a usable tax-lot ID for parcel document searches.")
    with ThreadPoolExecutor(max_workers=4) as pool:
        state = pool.submit(state_records, owner) if name else None
        if valid_bbl:
            dob = pool.submit(building_filings, bbl)
            if bbl[0] != "5":
                acris = pool.submit(land_records, bbl)
                owner_acris = pool.submit(owner_land_records, owner, bbl) if name else None
            else:
                evidence.acris_error = "Staten Island land records are kept by the Richmond County Clerk, not ACRIS"
                evidence.errors.append("Staten Island land records are maintained by the Richmond County Clerk.")
        if state:
            try:
                evidence.registration, evidence.state_candidates = state.result()
            except RecordsError as exc:
                evidence.state_error = str(exc)
                evidence.errors.append(f"NY Department of State lookup unavailable ({exc}).")
        if valid_bbl:
            try:
                evidence.filings = dob.result()
            except RecordsError as exc:
                evidence.errors.append(f"NYC Buildings lookup unavailable ({exc}).")
            if bbl[0] != "5":
                try:
                    evidence.documents, problems = acris.result()
                    evidence.parties_error = problems.get("parties")
                    evidence.doc_types_error = problems.get("doc_types")
                    evidence.references_error = problems.get("references")
                    if evidence.references_error:
                        evidence.errors.append(f"NYC ACRIS references unavailable ({evidence.references_error}).")
                    if evidence.parties_error:
                        evidence.errors.append(f"NYC ACRIS document parties unavailable ({evidence.parties_error}).")
                    if evidence.doc_types_error:
                        evidence.errors.append(f"NYC ACRIS document-type names unavailable ({evidence.doc_types_error}).")
                except RecordsError as exc:
                    evidence.acris_error = str(exc)
                    evidence.errors.append(f"NYC ACRIS lookup unavailable ({exc}).")
                if owner_acris:
                    try:
                        evidence.owner_documents, link_error = owner_acris.result()
                        if link_error:
                            evidence.errors.append(link_error)
                    except RecordsError as exc:
                        evidence.errors.append(f"NYC ACRIS owner-name lookup unavailable ({exc}).")
    return evidence

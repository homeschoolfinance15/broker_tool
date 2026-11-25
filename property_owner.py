"""NYC address-to-tax-lot lookup and a local CSV snapshot."""

import hashlib
import re
import time
from datetime import datetime, timezone
from uuid import uuid4

import requests

from public_records import owner_search_name

GEOSEARCH = "https://geosearch.planninglabs.nyc/v2/search"
PLUTO = "https://data.cityofnewyork.us/resource/64uk-42ks.json"
ACRIS_LEGALS = "https://data.cityofnewyork.us/resource/8h5j-fqxa.json"
ACRIS_MASTER = "https://data.cityofnewyork.us/resource/bnx9-e6tj.json"
ACRIS_PARTIES = "https://data.cityofnewyork.us/resource/636b-3b5g.json"
# Ownership-transfer document types whose party 2 is the grantee/buyer (ACRIS control codes, 7isb-wh4c).
DEED_TYPES = ("DEED", "DEEDO", "DEEDP", "DEED, RC", "DEED, LE", "CORRD", "CONDEED", "IDED", "REIT")
BOROUGHS = {"MANHATTAN", "BRONX", "BROOKLYN", "QUEENS", "STATEN ISLAND"}
CITY_ALIASES = {"NEW YORK": "MANHATTAN", "THE BRONX": "BRONX", "NEW YORK CITY": "NYC"}
SUFFIXES = {"STREET": "ST", "AVENUE": "AVE", "ROAD": "RD", "DRIVE": "DR", "BOULEVARD": "BLVD",
            "LANE": "LN", "COURT": "CT", "PLACE": "PL", "CIRCLE": "CIR"}
DIRECTIONS = {"NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W"}
AVENUE_ORDINALS = ("FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH",
                   "EIGHTH", "NINTH", "TENTH", "ELEVENTH", "TWELFTH")
OWNER_SUFFIX = re.compile(r"\b(?:LLC|LLP|LP|PLLC|INC|INCORPORATED|CORP|CORPORATION|LTD|LIMITED|PC|CO|COMPANY)$")
ENTITY_WORD = re.compile(
    r"\b(?:TRUST|BANK|ASSOCIATION|FOUNDATION|PARTNERSHIP|CHURCH|UNIVERSITY|HOA|TRUSTEES OF)\b"
    r"|^(?:CITY|COUNTY|STATE) OF\b|\b(?:CITY|COUNTY|STATE) OF$"
)


class DemoError(Exception):
    pass


def request_json(url, params, save, expected_type):
    for attempt in range(3):
        try:
            response = requests.get(url, params=params, timeout=6, allow_redirects=False)
        except (requests.ConnectionError, requests.Timeout) as exc:
            failure = type(exc).__name__
        except requests.RequestException as exc:
            raise DemoError(f"{url}: {type(exc).__name__}") from exc
        else:
            save(response)
            if 200 <= response.status_code < 300:
                try:
                    data = response.json()
                except ValueError as exc:
                    raise DemoError(f"{url}: invalid JSON") from exc
                if not isinstance(data, expected_type):
                    raise DemoError(f"{url}: unexpected JSON structure")
                return data
            failure = f"HTTP {response.status_code}"
            if response.status_code != 429 and response.status_code < 500:
                raise DemoError(f"{url}: {failure}")
        if attempt < 2:
            time.sleep(0.5 * 2**attempt)
    raise DemoError(f"{url}: {failure} (retry budget exhausted)")


def address_parts(address):
    parts = [part.strip().upper() for part in address.split(",")]
    if len(parts) == 4:
        parts[2:] = [" ".join(parts[2:])]
    if len(parts) != 3 or not all(parts):
        raise DemoError("Use a street, city, and two-letter state, with an optional ZIP")
    street, city, region = parts
    region = re.sub(r"^NEW YORK\b", "NY", region)
    match = re.fullmatch(r"([A-Z]{2})(?: +(\d{5})(?:-\d{4})?)?", region)
    if not match:
        raise DemoError("Use a two-letter state and an optional five-digit ZIP")
    return street_key(street), CITY_ALIASES.get(city, city), *match.groups()


def street_key(street):
    key = re.sub(r"\b(\d+)(?:ST|ND|RD|TH)\b", r"\1", street.upper().replace(".", ""))
    parts = key.split()
    if len(parts) > 3 and parts[0].isdigit():
        parts[1] = DIRECTIONS.get(parts[1], parts[1])
    if parts:
        parts[-1] = SUFFIXES.get(parts[-1], parts[-1])
    if len(parts) == 3 and parts[-1] == "AVE" and parts[1] in AVENUE_ORDINALS:
        parts[1] = str(AVENUE_ORDINALS.index(parts[1]) + 1)
    return " ".join(parts)


def normalize_owner(name):
    legal = re.split(r"\b(?:C\s*/\s*O|CARE OF)\b", name, maxsplit=1, flags=re.IGNORECASE)[0]
    legal = re.sub(r"(?:[\s,]+(?:E\.?T[.\s-]*AL|TRUSTEES?)[.,\s]*)+$", "", legal,
                   flags=re.IGNORECASE).strip(" ,")
    tokens = re.sub(r"(?<=\b[A-Z])\.(?=[A-Z]\b)", "", legal.upper())
    normalized = " ".join(re.findall(r"[^\W_]+", tokens))
    if not normalized:
        raise DemoError("The parcel does not list a usable owner name")
    entity = bool(OWNER_SUFFIX.search(normalized) or ENTITY_WORD.search(normalized))
    while OWNER_SUFFIX.search(normalized):
        shortened = OWNER_SUFFIX.sub("", normalized).strip()
        if not shortened:
            break
        normalized = shortened
    return {"recorded_name": name.strip(), "legal_name": legal,
            "normalized_name": normalized, "type": "entity" if entity else "unknown"}


def quoted(values):
    return ",".join("'" + value.replace("'", "''") + "'" for value in values)


def latest_deed(bbl, save):
    """Most recent recorded deed for a tax lot in ACRIS, with its grantee (buyer) names."""
    borough, block, lot = int(bbl[0]), int(bbl[1:6]), int(bbl[6:])
    legals = request_json(ACRIS_LEGALS, {"$where": f"borough={borough} AND block={block} AND lot={lot}",
                                         "$select": "document_id", "$limit": 1000}, save("acris-legals"), list)
    ids = sorted({row["document_id"] for row in legals if row.get("document_id")})
    deeds = []
    for start in range(0, len(ids), 100):
        deeds += request_json(ACRIS_MASTER, {
            "$where": f"document_id in ({quoted(ids[start:start + 100])}) AND doc_type in ({quoted(DEED_TYPES)})",
            "$select": "document_id,doc_type,crfn,document_date,recorded_datetime",
            "$order": "recorded_datetime DESC", "$limit": 1,
        }, save("acris-master"), list)
    if not deeds:
        return None
    deed = max(deeds, key=lambda row: row.get("recorded_datetime") or "")
    parties = request_json(ACRIS_PARTIES, {"document_id": deed["document_id"], "party_type": "2",
                                           "$select": "name", "$limit": 20}, save("acris-parties"), list)
    buyers = list(dict.fromkeys(" ".join(row["name"].split()) for row in parties if (row.get("name") or "").strip()))
    return {**deed, "grantees": buyers}


def nyc_rows(street, city, zip_code, fixtures, issues, store=True):
    address = f"{street}, {'New York City' if city == 'NYC' else city}, NY {zip_code or ''}".strip()
    digest = hashlib.sha256(address.encode()).hexdigest()[:16]

    def cache(source):
        def save(response):
            if not store:
                return
            folder = fixtures / "nyc_cache" / digest
            folder.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            (folder / f"{source}-{stamp}-{uuid4().hex}-{response.status_code}.body").write_bytes(response.content)
        return save

    def geosearch_lots(text):
        data = request_json(GEOSEARCH, {"text": text, "size": 20}, cache("geosearch"), dict)
        if not isinstance(data.get("features"), list):
            raise DemoError("NYC GeoSearch returned an invalid feature collection")
        found = {}
        for feature in data["features"]:
            record = feature["properties"]
            borough = (record.get("borough") or "").upper()
            if (record.get("source") != "nycpad" or borough not in BOROUGHS
                    or (city != "NYC" and borough != city)
                    or street_key(record.get("name") or "") != street):
                continue
            bbl = record.get("addendum", {}).get("pad", {}).get("bbl")
            if isinstance(bbl, str) and re.fullmatch(r"[1-5]\d{9}", bbl):
                found.setdefault(bbl, (borough, record.get("postalcode") or ""))
        return found

    lots = geosearch_lots(address)
    if zip_code and not lots:
        # GeoSearch ranks results near the typed ZIP, so a wrong ZIP can hide the building. Retry without it.
        lots = geosearch_lots(address.rsplit(" ", 1)[0])
    # The ZIP narrows the match when it agrees with the city, but never silently drops the only match.
    same_zip = {bbl: value for bbl, value in lots.items() if value[1] == zip_code} if zip_code else {}
    if same_zip:
        lots = same_zip
    if len(lots) != 1:
        return len(lots), []

    bbl, (borough, postal) = next(iter(lots.items()))
    zip_note = None
    if zip_code and postal != zip_code:
        zip_note = (f"You entered ZIP {zip_code}. This address resolved to ZIP {postal} on tax lot {bbl}. "
                    "The tax lot was used." if postal else
                    f"You entered ZIP {zip_code}. This address resolved to tax lot {bbl}, which has no ZIP on "
                    "record. The tax lot was used.")
    records = request_json(PLUTO, {"bbl": bbl, "$select": "ownername,version", "$limit": 2},
                           cache("pluto"), list)
    if len(records) != 1:
        raise DemoError(f"NYC PLUTO returned {len(records)} ownership records for BBL {bbl}")
    record = records[0]
    owner, deed = record.get("ownername"), None
    source = f"NYC Planning PLUTO {record.get('version') or ''}".strip()
    if not owner_search_name(owner):
        try:
            deed = latest_deed(bbl, cache)
        except DemoError as exc:
            issues.append(f"PLUTO lists no owner name and the ACRIS deed lookup failed: {exc}")
        else:
            if deed and deed["grantees"]:
                owner = deed["grantees"][0]
                recorded = (deed.get("recorded_datetime") or "")[:10]
                source = f"NYC ACRIS {deed['doc_type']} {deed.get('crfn') or deed['document_id']}, recorded {recorded}"
                issues.append(f"PLUTO lists {record.get('ownername') or 'no owner'!r}; owner taken from the "
                              f"buyer on the latest ACRIS deed ({source}).")
                if len(deed["grantees"]) > 1:
                    issues.append(f"That deed names {len(deed['grantees'])} buyers: {'; '.join(deed['grantees'])}.")
            else:
                issues.append(f"PLUTO lists {record.get('ownername') or 'no owner'!r} and ACRIS has no deed "
                              f"with a named buyer indexed to tax lot {bbl}.")
    return 1, [dict(street=street, city=borough, state="NY", zip=postal, parcel_id=bbl,
                    owner=owner, source=source, deed=deed, zip_note=zip_note)]


def find_owner(parts, fixtures, issues, store=True):
    """Resolve the owner of record from live NYC APIs only (GeoSearch, PLUTO, then ACRIS)."""
    street, city, state, zip_code = parts
    if state != "NY" or city not in BOROUGHS | {"NYC"}:
        raise DemoError("Property lookup covers NYC. Supply a NYC borough or New York City and NY")
    try:
        count, rows = nyc_rows(street, city, zip_code, fixtures, issues, store)
    except (KeyError, TypeError, AttributeError) as exc:
        raise DemoError(f"NYC lookup returned an unexpected response ({type(exc).__name__})") from exc
    if count != 1:
        detail = f"{count} matching tax lots" if count else "No matching NYC tax lot"
        raise DemoError(f"{detail} for the supplied address")
    row = rows[0]
    if not row["owner"] or not row["owner"].strip():
        raise DemoError("The parcel does not list an owner")
    return {
        **normalize_owner(row["owner"]), "source": row["source"], "parcel_id": row["parcel_id"],
        "parcel_address": f"{row['street']}, {row['city']}, NY {row['zip']}".strip(),
        "deed": row.get("deed"),
        "zip_note": row.get("zip_note"),
    }

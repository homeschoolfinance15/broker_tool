"""Shared review interface for Baselayer HTTP calls and local scenarios."""

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Protocol
from urllib.parse import quote
from uuid import uuid4

import requests

BASE_URL = "https://api.baselayer.com"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "baselayer"


class BaselayerError(Exception):
    pass


class BaselayerNoMatch(BaselayerError):
    """The search completed but returned no business for the input."""


@dataclass
class Review:
    search: dict
    liens: list | None = None
    dockets: list | None = None
    peers: list = field(default_factory=list)
    scenario: str = ""
    errors: list = field(default_factory=list)


class Baselayer(Protocol):
    def review(self, query: dict | None) -> Review: ...


def search_input(name, address):
    """Trim outer whitespace while preserving sandbox-significant spelling."""
    return {"name": name.strip(), "address": address.strip()}


class MockBaselayer:
    def review(self, query):
        street = query["address"].partition(",")[0].upper() if query else ""
        if street == "770 EASTERN PARKWAY":
            case = "shared_address"
        elif street in {"350 5 AVE", "350 5 AVENUE"}:
            case = "clean"
        else:
            case = "lien_and_case"
        # Officer titles and registration values are inferred sample data using documented field names.
        data = json.loads((FIXTURES / f"{case}.json").read_text(encoding="utf-8"))
        return Review(**data)


class LiveBaselayer:
    def __init__(self, key):
        self.key = key
        self.seen = {}
        self.lock = Lock()

    def request(self, method, path, body=None, timeout=8):
        headers = {"X-API-Key": self.key, "Accept": "application/json"}
        if method == "POST":
            headers["Idempotency-Key"] = str(uuid4())
        try:
            response = requests.request(method, BASE_URL + path, headers=headers,
                                        json=body, timeout=timeout, allow_redirects=False)
        except requests.RequestException as exc:
            raise BaselayerError(f"{path}: {type(exc).__name__}") from exc
        if not 200 <= response.status_code < 300:
            hint = " Check the API key and its product access." if response.status_code in (401, 403) else ""
            raise BaselayerError(f"{path}: HTTP {response.status_code}.{hint}")
        try:
            data = response.json()
        except ValueError as exc:
            raise BaselayerError(f"{path}: expected a JSON response.") from exc
        if not isinstance(data, dict):
            raise BaselayerError(f"{path}: expected a JSON object.")
        return data

    def completed(self, path, body):
        deadline = time.monotonic() + 35
        result = self.request("POST", path, body)
        while result.get("state") in {"PENDING", "EXECUTING"}:
            resource_id = result.get("id")
            if not isinstance(resource_id, str) or not resource_id:
                raise BaselayerError(f"{path}: missing search ID.")
            if time.monotonic() + 2 >= deadline:
                raise BaselayerError(f"{path}: polling timed out.")
            time.sleep(2)
            result = self.request("GET", f"{path}/{quote(resource_id, safe='')}",
                                  timeout=min(8, max(0.1, deadline - time.monotonic())))
        if result.get("state") != "COMPLETED":
            state = result.get("state", "missing state")
            detail = result.get("error")
            detail = f" ({detail})" if isinstance(detail, str) and detail.strip() else ""
            raise BaselayerError(f"{path} ended in state {state}{detail}")
        return result

    def review(self, query):
        if not query:
            raise BaselayerError("No usable owner name was available for Business Search.")
        if not self.key:
            raise BaselayerError("no API key was entered")
        review = Review(self.completed("/searches", query))
        business = review.search.get("business") or {}
        business_id = business.get("id")
        if not business_id:
            raise BaselayerNoMatch("Business Search completed with no business")
        # Keep only the recent profiles needed for this session's address comparisons.
        with self.lock:
            review.peers = [profile for key, profile in self.seen.items() if key != business_id]
            self.seen[business_id] = {key: business.get(key) for key in
                                      ("id", "name", "addresses", "registrations", "business_officers")}
            if len(self.seen) > 50:
                self.seen.pop(next(iter(self.seen)))
        for path, field_name, target in (
            ("/lien_searches", "filings", "liens"),
            ("/docket_searches", "dockets", "dockets"),
        ):
            try:
                result = self.completed(path, {"type": "Business", "business_id": business_id})
                items = result.get(field_name)
                if not isinstance(items, list):
                    raise BaselayerError(f"{path}: no {field_name} list returned.")
                setattr(review, target, items)
            except BaselayerError as exc:
                review.errors.append(str(exc))
        return review

    def add_to_portfolio(self, search_id):
        """Explicit enrollment only. A comparison does not activate monitoring."""
        return self.request("POST", "/portfolio/items", {"business_search_id": search_id})


def registered_addresses(business):
    registrations = business.get("registrations") or []
    candidates = [record["address"] for record in registrations if record.get("address")]
    candidates.extend(address for address in business.get("addresses") or [] if "SOS" in (address.get("sources") or []))
    return {address_key(address): address for address in candidates if address_key(address)}


def address_key(address):
    parts = tuple(" ".join(str(address.get(key) or "").upper().split()) for key in ("street", "city", "state", "zip"))
    return parts if all(parts[:3]) else None


def shared_addresses(review):
    business = review.search.get("business") or {}
    officers = {
        officer["name"].casefold(): officer["name"]
        for officer in business.get("business_officers") or [] if officer.get("name")
    }
    peers_by_address = [(peer, registered_addresses(peer)) for peer in review.peers]
    for key, address in registered_addresses(business).items():
        matches = []
        for peer, peer_addresses in peers_by_address:
            if key not in peer_addresses or peer.get("id") == business.get("id"):
                continue
            common = sorted({officers[name.casefold()] for officer in peer.get("business_officers") or []
                             if (name := officer.get("name")) and name.casefold() in officers})
            matches.append({"name": peer["name"], "officers": common})
        yield {"text": ", ".join(str(address[key]) for key in ("street", "city", "state", "zip")
                                 if address.get(key)), "matches": matches}

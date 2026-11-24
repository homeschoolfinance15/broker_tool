"""Local property-owner lookup with an on-demand Baselayer query.

Nothing is written to disk or kept in memory between requests: the city lookup runs without its
response cache, no report file is saved, and the Baselayer API key typed into the page is used for
that single request and then discarded (no session, cookie, log line or environment variable).
"""

import os
import re
import time

from flask import Flask, render_template, request

import run
from baselayer_client import BaselayerError, LiveBaselayer, MockBaselayer, search_input, shared_addresses
from public_records import collect, owner_search_name

BOROUGHS = ("Manhattan", "Brooklyn", "Queens", "Bronx", "Staten Island")


def form_address(street, borough, zip_code):
    if not street or "," in street or len(street) > 150:
        raise ValueError("Enter the building number and street in the Street address field.")
    if borough not in BOROUGHS:
        raise ValueError("Choose a NYC borough.")
    if zip_code and not re.fullmatch(r"[0-9]{5}", zip_code):
        raise ValueError("Enter a five-digit ZIP code or leave it blank.")
    return f"{street}, {borough}, NY {zip_code}".rstrip()


def create_app():
    app = Flask(__name__)

    @app.after_request
    def no_store(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.route("/", methods=["GET", "POST"])
    def index():
        street = " ".join(request.form.get("street", "").split())
        borough = request.form.get("borough", "").strip()
        zip_code = "".join(request.form.get("zip_code", "").split())
        form_error, address = "", ""
        owner, elapsed, query, evidence, candidate_name, issues = None, None, None, None, None, []
        if request.method == "POST":
            try:
                address = form_address(street, borough, zip_code)
            except ValueError as exc:
                form_error = str(exc)
        if address:
            start = time.perf_counter()
            current = run.owner_report(address, store=False)
            elapsed = time.perf_counter() - start
            owner, issues = current["owner"], current["issues"]
            if owner:
                candidate_name = owner_search_name(owner["legal_name"])
                evidence = collect(owner)
                registration = evidence.registration if evidence else None
                if candidate_name:
                    name = registration["current_entity_name"] if registration else candidate_name
                    query = search_input(name, owner["parcel_address"])
        return render_template("index.html", street=street, borough=borough, boroughs=BOROUGHS,
                               zip_code=zip_code, form_error=form_error, owner=owner, elapsed=elapsed,
                               issues=issues, query=query, evidence=evidence, candidate_name=candidate_name)

    @app.post("/baselayer")
    def baselayer():
        """Run one Baselayer review with the key and search input sent in this request body."""
        data = request.get_json(silent=True) or {}
        values = {field: data.get(field) if isinstance(data.get(field), str) else ""
                  for field in ("api_key", "name", "address", "source")}
        sample = values["source"] == "sample"
        query, review, errors = None, None, []
        if not values["name"].strip() or not values["address"].strip():
            errors.append("Enter the business name and address to search.")
        elif len(values["name"]) > 300 or len(values["address"]) > 300:
            errors.append("Name and address must be 300 characters or fewer.")
        elif not sample and not values["api_key"].strip():
            errors.append("Paste a Baselayer API key first.")
        else:
            query = search_input(values["name"], values["address"])
            client = MockBaselayer() if sample else LiveBaselayer(values["api_key"].strip())
            try:
                review = client.review(query)
            except (BaselayerError, OSError, ValueError) as exc:
                errors.append(str(exc))
            finally:
                del client
        values.clear()
        addresses = list(shared_addresses(review)) if review else []
        return render_template("_baselayer.html", query=query, review=review, errors=errors,
                               addresses=addresses, sample=sample)

    return app


# Module-level app for WSGI hosts such as Vercel, which look for `app` in app.py.
app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")))

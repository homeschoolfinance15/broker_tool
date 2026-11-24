"""Find a NYC property owner and show the Baselayer search input."""

import argparse
import json
from pathlib import Path
from uuid import uuid4

from property_owner import DemoError, address_parts, find_owner

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "fixtures"


def owner_report(address, store=True):
    """store=False skips the response cache under fixtures/nyc_cache (the web app writes nothing)."""
    report = {"address": address, "owner": None, "baselayer_request_preview": None, "issues": []}
    try:
        owner = find_owner(address_parts(address), FIXTURES, report["issues"], store)
        report["owner"] = owner
        if owner["type"] == "entity":
            report["baselayer_request_preview"] = {
                "method": "POST",
                "url": "https://api.baselayer.com/searches",
                "body": {"name": owner["legal_name"], "address": owner["parcel_address"]},
            }
        elif owner["type"] == "unknown":
            report["issues"].append("The published owner name does not establish a person or business type.")
    except (DemoError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        report["issues"].append(str(exc))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", required=True, help="street, NYC borough or city, NY [ZIP]")
    args = parser.parse_args()
    report = owner_report(args.address)
    path = ROOT / "reports" / f"{uuid4().hex}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    output = json.dumps(report, indent=2)
    path.write_text(output + "\n", encoding="utf-8")
    print(output)
    print(f"Report saved to {path}")
    return 0 if report["owner"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

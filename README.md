# NYC property owner lookup

```bash
python -m pip install -r requirements.txt
python run.py --address "350 5th Ave, Manhattan, NY 10118"
```

NYC GeoSearch finds the tax lot. NYC Planning PLUTO supplies the recorded owner name. The report shows that name, the tax lot ID, the resolved owner and, for an entity, the proposed Baselayer Business Search request. It sends no Baselayer requests. The full JSON is saved under `reports/`.

When PLUTO has no usable owner name (for example `UNAVAILABLE OWNER`), the lookup falls back to [NYC ACRIS](https://www.nyc.gov/site/finance/property/acris.page): it finds the most recently recorded deed indexed to the same tax lot and uses that deed's buyer (party 2) as the owner. The report shows which deed was used and its recording date, and lists every buyer if the deed names more than one. If ACRIS has no such deed (common for condo billing lots, whose deeds are recorded per unit), the report says so.

Every lookup calls the live NYC APIs. There is no local spreadsheet fallback: if the city services are unreachable, the report says so. The command line caches city responses under `fixtures/nyc_cache/`.

ACRIS has no separate API of its own. The NYC Department of Finance publishes the ACRIS index on NYC Open Data, and this app queries it through the free Socrata (SODA) JSON API: [Master](https://data.cityofnewyork.us/d/bnx9-e6tj), [Legals](https://data.cityofnewyork.us/d/8h5j-fqxa), [Parties](https://data.cityofnewyork.us/d/636b-3b5g), and [Document Control Codes](https://data.cityofnewyork.us/d/7isb-wh4c). No key is required.

[NYC GeoSearch](https://geosearch.planninglabs.nyc/docs/) · [NYC PLUTO](https://data.cityofnewyork.us/d/64uk-42ks) · [Baselayer Business Search](https://docs.baselayer.com/docs/getting-started)

## Local comparison app

```bash
python -m pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000. Enter the street, select the borough, and optionally enter a five-digit ZIP, then press **Look up owner**. The left side shows the owner found from city records (PLUTO, or the latest ACRIS deed when PLUTO has no name).

With live property lookup, the app gathers records before preparing the Baselayer search:

- [NY Department of State active registry](https://data.ny.gov/Economic-Development/Active-Corporations-Beginning-1800/n9v6-gdp6) looks for a matching legal name and displays the DOS ID, entity type, filing date, and any listed CEO or agent. A unique exact name match supplies the search name. Similar names are leads only.
- [NYC ACRIS](https://www.nyc.gov/site/finance/property/acris.page) automatically searches the tax lot and the recorded owner name. The tax-lot search shows every document ACRIS indexes to the lot, newest first: document type, recorded and document dates, amount, percent transferred, and every party with its role (for example Grantor/Seller, Grantee/Buyer, Mortgagor/Borrower, Mortgagee/Lender) and listed address. The owner-name search lists every matching document. For owner-name matches, it separately checks whether the document is indexed against the same tax lot. A name match alone is a lead. Staten Island land records are outside ACRIS coverage. The panel links to the state's [condo offering-plan search](https://offeringplandatasearch.ag.ny.gov/REF/welcome.jsp) for manual follow-up.
- [NYC DOB NOW filings](https://data.cityofnewyork.us/Housing-Development/DOB-NOW-Build-Job-Application-Filings/w9ak-ipjd) shows every filing for the exact tax lot, with job type, status, and the owner or company listed on each application. These names are leads and do not replace the current property owner.

Each upstream failure appears in the public-records panel.

### Querying Baselayer from the page

After a lookup, the **With Baselayer** panel is pre-filled with the business name and address the lookup produced. Both fields can be edited. Paste a Baselayer API key (sandbox or production) and press **Query Baselayer**. The app runs Business Search, then the lien search and docket search for the returned `business_id`, polling every two seconds, and shows the results in place. **Show sample data** renders the bundled fictional profiles instead, with no network call.

**Nothing is stored.** The key is sent from the page to the local app in the body of that one request, passed in the `X-API-Key` header to `api.baselayer.com`, and then discarded. It is never put in a cookie, session, environment variable, log line, or file, and it is never sent back to the browser. The web app also turns off the city-response cache and writes no report files. Responses carry `Cache-Control: no-store`. Run locally, the app listens only on 127.0.0.1. (The command-line `run.py` still caches city responses and saves a JSON report.)

The sandbox returns only Baselayer's predefined test businesses, so a real NYC owner will usually come back as a no-match there. Real owners need a production key. Errors such as an invalid key (HTTP 401) appear in the panel. No TIN is submitted.

The app uses the published `/searches`, `/lien_searches`, `/docket_searches`, and `business_id` spellings. Because no profiles are kept between queries, shared-address links only appear in the sample data. The portfolio method in `baselayer_client.py` is for explicit enrollment only, and a query never enrolls a business in monitoring. [Baselayer API reference](https://docs.baselayer.com/api-reference/openapi.json)

## Deploying to Vercel

`app.py` exposes a module-level Flask `app`, which Vercel's Python runtime detects with no extra configuration. `requirements.txt` lists the dependencies. Import the GitHub repository in the Vercel dashboard (or run `vercel` in this folder) and deploy. No environment variables are needed, because the Baselayer key is typed into the page.

Once deployed, the page is public. Anyone with the URL can run lookups, and a key typed into the page travels over HTTPS to the Vercel function for that one request. The app stores nothing, but Vercel request logs record the URL path, not the request body. A full Baselayer query can take up to about 105 seconds of polling, so keep the function's maximum duration at Vercel's Fluid compute default (300 seconds) or higher.

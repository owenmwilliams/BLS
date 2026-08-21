#!/usr/bin/env python3
"""Pull US construction industry data from the Census Bureau API.

Outputs two CSVs:

  trade_receipts.csv   -- 2022 Economic Census (ecnbasic) totals for NAICS
                          236/237/238 plus 561730 and 541340.
  trade_size_bands.csv -- 2022 County Business Patterns (cbp) establishment
                          counts by employment size class for NAICS
                          236/237/238 plus 561730.

No API key is required at this request volume.

Failure modes handled:
  * A rejected variable name (e.g. PAYANN not published for an endpoint)
    causes the query to be retried without PAYANN.
  * A wildcard query that returns no rows falls back to querying the
    3-digit code and each 4-digit child code individually.
  * Any code that still returns no data is printed at the end rather than
    being silently dropped.
"""

import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ECN_URL = "https://api.census.gov/data/2022/ecnbasic"
CBP_URL = "https://api.census.gov/data/2022/cbp"

ECN_VARS = ["NAICS2022_LABEL", "ESTAB", "RCPTOT", "EMP", "PAYANN"]
CBP_VARS = ["NAICS2017_LABEL", "ESTAB", "EMP", "PAYANN", "EMPSZES", "EMPSZES_LABEL"]

# 4-digit children used when a 3-digit wildcard comes back empty.
FOUR_DIGIT = {
    "236": ["2361", "2362"],
    "237": ["2371", "2372", "2373", "2379"],
    "238": ["2381", "2382", "2383", "2389"],
}

USER_AGENT = "census-construction-export/1.0"
MAX_ATTEMPTS = 4
TIMEOUT = 120

# Codes that returned nothing, reported at the end.
EMPTY_QUERIES = []


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def fetch(base_url, get_vars, naics_param, naics_value):
    """GET one Census query. Returns (rows, used_vars) or (None, used_vars).

    rows is a list of dicts keyed by variable name. None means "no data"
    (HTTP 204 or an empty/no-results response). Raises on hard failures.
    """
    variables = list(get_vars)
    while True:
        params = {
            "get": ",".join(variables),
            "for": "us:*",
            naics_param: naics_value,
        }
        url = base_url + "?" + urllib.parse.urlencode(params, safe="*:")
        try:
            payload = _request(url)
        except VariableRejected as exc:
            if "PAYANN" in variables:
                log("  variable rejected (%s) -- dropping PAYANN and retrying" % exc)
                variables = [v for v in variables if v != "PAYANN"]
                continue
            raise
        if not payload or len(payload) < 2:
            return None, variables
        header, data = payload[0], payload[1:]
        if not data:
            return None, variables
        return [dict(zip(header, row)) for row in data], variables


class VariableRejected(Exception):
    pass


def _request(url):
    """Return parsed JSON, or None when the API reports no matching data."""
    last_error = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                if resp.status == 204:
                    return None
                body = resp.read().decode("utf-8", "replace").strip()
            if not body:
                return None
            try:
                return json.loads(body)
            except json.JSONDecodeError:
                # The API answers 200 with a plain-text notice in some
                # no-results cases.
                if _looks_empty(body):
                    return None
                raise RuntimeError("unparseable response from %s: %s" % (url, body[:300]))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace").strip()
            if exc.code in (400, 404):
                if _looks_rejected_variable(body):
                    raise VariableRejected(body[:200])
                if _looks_empty(body):
                    return None
                raise RuntimeError("HTTP %d from %s: %s" % (exc.code, url, body[:300]))
            if exc.code in (429, 500, 502, 503, 504):
                last_error = "HTTP %d: %s" % (exc.code, body[:200])
            else:
                raise RuntimeError("HTTP %d from %s: %s" % (exc.code, url, body[:300]))
        except urllib.error.URLError as exc:
            last_error = str(exc.reason)
        except TimeoutError as exc:
            last_error = "timeout: %s" % exc
        if attempt < MAX_ATTEMPTS:
            delay = 2 ** attempt
            log("  request failed (%s) -- retrying in %ds" % (last_error, delay))
            time.sleep(delay)
    raise RuntimeError("giving up on %s after %d attempts: %s"
                       % (url, MAX_ATTEMPTS, last_error))


def _looks_rejected_variable(body):
    lowered = body.lower()
    return any(marker in lowered for marker in (
        "unknown variable",
        "invalid variable",
        "not a valid variable",
        "error: unknown/unsupported",
    ))


def _looks_empty(body):
    lowered = body.lower()
    return any(marker in lowered for marker in (
        "no data",
        "no records",
        "there were no results",
        "unsupported geography hierarchy",
    ))


def collect(base_url, get_vars, naics_param, codes):
    """Query each code, falling back to 4-digit children on an empty wildcard.

    Returns (rows, dropped_vars) where dropped_vars is the set of variables
    the API refused for at least one query.
    """
    rows = []
    dropped = set()
    active = list(get_vars)

    for code in codes:
        wildcard = code.endswith("*")
        log("querying %s=%s" % (naics_param, code))
        result, active = fetch(base_url, active, naics_param, code)
        dropped |= set(get_vars) - set(active)
        if result:
            log("  %d rows" % len(result))
            rows.extend(result)
            continue

        base = code.rstrip("*")
        children = FOUR_DIGIT.get(base) if wildcard else None
        if not children:
            log("  NO DATA for %s" % code)
            EMPTY_QUERIES.append("%s=%s" % (naics_param, code))
            continue

        log("  no rows for wildcard %s -- falling back to individual codes" % code)
        # The 3-digit total is not covered by the 4-digit fallbacks, so ask
        # for it explicitly.
        for fallback in [base] + ["%s*" % child for child in children]:
            log("  querying %s=%s" % (naics_param, fallback))
            sub, active = fetch(base_url, active, naics_param, fallback)
            dropped |= set(get_vars) - set(active)
            if sub:
                log("    %d rows" % len(sub))
                rows.extend(sub)
                continue
            tried = fallback
            # A 4-digit wildcard with no children may still have an exact row.
            if fallback.endswith("*"):
                exact = fallback.rstrip("*")
                log("    no rows -- retrying %s=%s exactly" % (naics_param, exact))
                sub, active = fetch(base_url, active, naics_param, exact)
                dropped |= set(get_vars) - set(active)
                if sub:
                    log("    %d rows" % len(sub))
                    rows.extend(sub)
                    continue
                tried = "%s (and %s)" % (fallback, exact)
            log("    NO DATA for %s" % tried)
            EMPTY_QUERIES.append("%s=%s" % (naics_param, tried))

    return rows, dropped


def naics_level(code):
    """Number of digits in a NAICS code (Census uses forms like '31-33')."""
    return len(re.sub(r"\D", "", code or ""))


def write_receipts(rows, path):
    header = ["naics_code", "naics_label", "establishments", "receipts_thousands",
              "employment", "annual_payroll_thousands", "naics_level"]
    seen = {}
    for row in rows:
        code = (row.get("NAICS2022") or "").strip()
        if not code:
            continue
        seen[code] = [
            code,
            row.get("NAICS2022_LABEL") or "",
            row.get("ESTAB") or "",
            row.get("RCPTOT") or "",
            row.get("EMP") or "",
            row.get("PAYANN") or "",
            naics_level(code),
        ]
    out = [seen[code] for code in sorted(seen)]
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(out)
    return len(out)


def write_size_bands(rows, path):
    header = ["naics_code", "naics_label", "employment_size_class", "establishments"]
    seen = {}
    for row in rows:
        code = (row.get("NAICS2017") or "").strip()
        if not code:
            continue
        key = (code, row.get("EMPSZES") or "")
        seen[key] = [
            code,
            row.get("NAICS2017_LABEL") or "",
            row.get("EMPSZES_LABEL") or row.get("EMPSZES") or "",
            row.get("ESTAB") or "",
        ]
    out = [seen[key] for key in sorted(seen)]
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(out)
    return len(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default=".", help="directory for the CSV output")
    args = parser.parse_args()

    receipts_path = "%s/trade_receipts.csv" % args.out_dir.rstrip("/")
    bands_path = "%s/trade_size_bands.csv" % args.out_dir.rstrip("/")

    log("=== File 1: %s (ecnbasic, NAICS2022) ===" % receipts_path)
    ecn_codes = ["236*", "237*", "238*", "561730", "541340"]
    ecn_rows, ecn_dropped = collect(ECN_URL, ECN_VARS, "NAICS2022", ecn_codes)
    if ecn_dropped:
        log("dropped variables for ecnbasic: %s" % ", ".join(sorted(ecn_dropped)))
    written = write_receipts(ecn_rows, receipts_path)
    log("wrote %d rows to %s" % (written, receipts_path))

    log("=== File 2: %s (cbp, NAICS2017) ===" % bands_path)
    cbp_codes = ["236*", "237*", "238*", "561730"]
    cbp_rows, cbp_dropped = collect(CBP_URL, CBP_VARS, "NAICS2017", cbp_codes)
    if cbp_dropped:
        log("dropped variables for cbp: %s" % ", ".join(sorted(cbp_dropped)))
    written = write_size_bands(cbp_rows, bands_path)
    log("wrote %d rows to %s" % (written, bands_path))

    if EMPTY_QUERIES:
        log("")
        log("Queries that returned no data (%d):" % len(EMPTY_QUERIES))
        for query in EMPTY_QUERIES:
            log("  %s" % query)
    else:
        log("every query returned data")


if __name__ == "__main__":
    main()

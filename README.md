# README
BLS This script will read BLS .csv data and save a polar bar chart (current.png) that 
represent the percentage of total employment (width of the pie slice) as well as the 
average salary of each position (length of the pie slice). This script works well with 
the BLS data file included here (/owenmwilliams/BLS/bls.csv). Note that this data is 
several years out of date and the script has yet to be tested with new data. There are 
two variables that should be selected: the occupations to be compared and the states and
territories to compare. The script will then generate your graph (as current.png) as well
as an "Other" graph that contains all of the occupations with a lower percentage 
(current_other.png). These pictures will be written over if the script is run again.

## census_construction_export.py

Pulls US construction industry data from the Census Bureau API (no API key
needed at this volume) and writes two CSVs:

- `trade_receipts.csv` — 2022 Economic Census (`ecnbasic`, NAICS2022) totals for
  NAICS 236/237/238 at every level returned (3-, 4-, 5-, 6-digit), plus 561730
  (Landscaping Services) and 541340 (Drafting Services). Columns:
  `naics_code, naics_label, establishments, receipts_thousands, employment,
  annual_payroll_thousands, naics_level`.
- `trade_size_bands.csv` — 2022 County Business Patterns (`cbp`, NAICS2017 —
  this endpoint uses the 2017 vintage) establishment counts by employment size
  class for NAICS 236/237/238 and 561730. Columns:
  `naics_code, naics_label, employment_size_class, establishments`.

Run it with `python3 census_construction_export.py [--out-dir DIR]`. Only the
standard library is required. Progress and diagnostics go to stderr.

If the API rejects a variable name the query is retried without `PAYANN`; if a
wildcard returns no rows the script falls back to the 3-digit code and each
4-digit child individually. Any code that still returns nothing is listed at the
end of the run rather than silently dropped.

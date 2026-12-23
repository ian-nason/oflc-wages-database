# oflc-wages — Data Dictionary

OFLC prevailing-wage schedule library, July 2021–June 2022 through July
2026–June 2027, from https://flag.dol.gov/wage-data/wage-data-downloads.
One DuckDB; everything verbatim from the source files, decimals proven to
round-trip. Attach as `db`:

```sql
ATTACH '<attach_url>' AS db;
```

## Semantics you must not skip

* **Two schedule families, never merged.** `ALC` is the all-industries
  schedule ("should be used for most prevailing wage determinations", source
  readme). `EDC` covers ACWIA educational/research institutions only. Pick a
  family explicitly; the same (area, SOC) pair appears in both with different
  wages.
* **`geo_lvl` is a geography-level indicator (values '1'–'4'), NOT a wage
  level.** Wage levels are the four `level1`–`level4` columns.
* **`average` is the H-2 program average wage.** It is *not* a valid wage
  level for H-1B or PERM prevailing-wage purposes (source readme).
* **Units are the source's.** Most wages are hourly; rows labeled
  `Annual Wage` are annual salaries. The `label` column only exists from the
  2023-24 vintage on (`label_column_present = false` before that); for
  2021-22 and 2022-23 the annual-occupation convention lives in that
  vintage's technical release notes (shipped under `evidence/technical-notes/`
  in the builder repo). Nothing is converted between hourly and annual here.
* **`High Wage` rows keep NULL levels with a non-NULL average** — that is the
  source's shape (verified build gate), not missing data. Other labels seen:
  `No Leveled Wage`, `No ACWIA`.
* **Wage years run July 1 – June 30.** The 2025-26 vintage carried here is
  the **August 1, 2025 revision** (`edition = 2025-08-01`; the live site
  distributes only the revised file; the superseded July 1, 2025 original is
  not available there). All other vintages have `edition` = July 1.
* **Documented source repairs (counted in `evidence/validation.json`,
  nothing else altered):** (1) a few hundred `Area` values in the 2022-23 and
  2023-24 ALC exports (and one 2024-25 `CountyTownName`) carry trailing-space
  padding — join keys are stripped, with per-file counts in
  `join_key_trims`; (2) `oes_soc_occs.csv` descriptions in 2021-22/2022-23/
  2023-24 contain unescaped inner quotes that break CSV quoting — overflow
  fields are rejoined with ',' into the description (counts in
  `csv_width_repairs`); (3) five source files are not UTF-8 (CP1252 smart
  quotes in old `oes_soc_occs.csv`; CP437 'ü' in "Mayagüez" in 2021-22 and
  2023-24 `Geography.csv`) — decoded accordingly (`non_utf8_source_files`).
* **Area codes are vintage-specific.** Always join `geography` within the
  same `wage_year`; county/town composition of areas changes across vintages
  (e.g. 4,988 Geography rows in 2021-22 vs 3,275 in 2026-27).

## Tables

### schedule_wages
One row per vintage × schedule family × source CSV row (lossless key
`(wage_year, schedule_family, source_line)`).

| column | type | notes |
|---|---|---|
| wage_year | VARCHAR | '2021-22' … '2026-27' |
| edition | DATE | release edition; 2025-26 = 2025-08-01 revision |
| effective_from / effective_to | DATE | wage-year validity (July 1 / June 30) |
| schedule_family | VARCHAR | 'ALC' or 'EDC' |
| area | VARCHAR | OFLC/BLS area code, verbatim |
| soc_code | VARCHAR | NN-NNNN (validated) |
| geo_lvl | VARCHAR | geography level '1'–'4' — NOT a wage level |
| level1 … level4 | DECIMAL(12,2) | wage levels I–IV, source units, NULL where unavailable |
| average | DECIMAL(12,2) | H-2 average; not an H-1B/PERM level |
| label | VARCHAR | verbatim ('Annual Wage', 'High Wage', 'No Leveled Wage', 'No ACWIA'); NULL = unlabeled |
| label_column_present | BOOLEAN | false for 2021-22/2022-23 (column absent in source) |
| source_file | VARCHAR | 'ALC_Export.csv' / 'EDC_Export.csv' |
| source_line | BIGINT | 1-based data-row number in that CSV |

### geography
Area → county/town composition, one row per source row per vintage
(many-to-many: multi-county areas repeat the area code). Validity interval
`valid_from`/`valid_to` = the vintage's wage year. Columns: `wage_year`,
`edition`, `valid_from`, `valid_to`, `area`, `area_name`, `state_ab`,
`state`, `county_town_name`, `source_line`.

### soc_occupations
OES/SOC codes, titles, descriptions per vintage (`oes_soc_occs.csv`).

### onet_soc_crosswalk
O*NET ↔ OES/SOC occupation bridge per vintage with validity interval
(`xwalk_plus.csv`): `oes_soc_code`, `oes_soc_title`, `trunc_onet_code`,
`onet_code`, `onet_title`.

### onet_occupations
O*NET occupation detail incl. job zone and DOL training code — only the
vintages that shipped `Onet_Occs.csv` (2021-22 … 2024-25).

### acwia_crosswalk
ACWIA O*NET→OES/SOC crosswalk workbooks, one row per workbook row; `as_of`
distinguishes in-vintage editions (2024-25 shipped both "as of July 2024"
and "as of June 2025").

### occupation_education / occupation_job_zones
The education-level and job-zone workbook sheets per vintage (incl. the
"Appendix A SOC Codes" education sheet), columns verbatim; `sheet` names the
source worksheet.

### qa_value_roundtrip
Any wage value whose decimal parse did not reproduce the source string
exactly (build gate; expected empty).

### sources
One row per retained member file per vintage: zip URL / SHA-256 / bytes /
retrieval time, member file name / bytes / SHA-256, and whether it was
loaded as a table or retained in the builder repo (technical-notes PDFs,
readme).

## Views

* **county_schedule_wages** — `schedule_wages` joined to `geography` within
  vintage: one row per schedule row per constituent county/town.
* **wage_year_editions** — one row per vintage: edition, wage-year dates,
  ALC/EDC row counts.

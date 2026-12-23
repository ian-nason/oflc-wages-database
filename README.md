# oflc-wages-database

Builder for the **oflc-wages** dataset: the DOL Office of Foreign Labor
Certification prevailing-wage schedule library (flag.dol.gov), all six
wage-year vintages 2021-22 through 2026-27, as one DuckDB published to
[Nason/oflc-wages-database](https://huggingface.co/datasets/Nason/oflc-wages-database).

## Pipeline

1. Download the six vintage zips from
   https://flag.dol.gov/wage-data/wage-data-downloads and extract each into
   `<downloads>/ext/<vintage>/`; pinned SHA-256/bytes live in
   `build_database.py` and `evidence/source-manifest.json`.
2. `python build_database.py --src <downloads> --out data/oflc_wages.duckdb
   --validation-out evidence/validation.json` — loads everything verbatim
   behind four hard gates (source identity, losslessness incl. decimal
   round-trip, structure, label semantics).
3. `python tests/test_database.py --src <downloads>` — independent acceptance
   tests incl. random row comparison against the source CSVs.
4. `python publish_to_hf.py` — exact-identity release via datapond-build.

## Semantics (do not skip)

See `DICTIONARY.md`. In particular: ALC and EDC are different schedule
families; `geo_lvl` is a geography indicator, not a wage level; `average` is
the H-2 average, not an H-1B/PERM level; `High Wage` rows keep NULL levels by
design; wage units are the source's (hourly for most occupations, annual for
`Annual Wage` rows; the label column only exists from 2023-24 on). The
2025-26 vintage is the **August 1, 2025 revision** — the only edition the
live site distributes; the superseded July 1, 2025 original is recorded as
unavailable, not silently substituted.

Technical release notes PDFs and the source readmes are retained verbatim
under `evidence/technical-notes/`.

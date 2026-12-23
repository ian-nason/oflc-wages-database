# Changelog

## 2026-12-22 — Initial release

- All six OFLC wage-year vintages (July 2021–June 2022 through July
  2026–June 2027) from flag.dol.gov, pinned by SHA-256, loaded verbatim:
  ALC and EDC schedule exports with lossless source-row keys and decimal
  round-trip proof, vintage-versioned Geography (county/town composition),
  OES/SOC occupation lists, O*NET↔SOC and ACWIA crosswalks, education and
  job-zone workbook sheets, plus a `sources` provenance table.
- The 2025-26 vintage is the August 1, 2025 revision (its own edition,
  `edition = 2025-08-01`); the superseded July 1, 2025 original is not
  distributed on the live site and is documented as unavailable.
- Technical release notes PDFs retained in the builder repo
  (`evidence/technical-notes/`), hashed in `sources`.

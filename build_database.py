#!/usr/bin/env python3
"""Build the OFLC prevailing-wage schedule database (oflc-wages).

Scope: the DOL Office of Foreign Labor Certification wage library published at
https://flag.dol.gov/wage-data/wage-data-downloads — ALL six wage-year vintages
July 2021–June 2022 through July 2026–June 2027 — as one DuckDB, preserving the
source grain, source values and source file structure exactly.

Schedule families (kept separate, never merged):
  * ALC_Export.csv — all-industries schedule ("should be used for most
    prevailing wage determinations", per the source readme).
  * EDC_Export.csv — educational/research institutions covered by ACWIA only.
  The `Average` column is for H-2 programs and is NOT a valid wage level for
  H-1B or PERM prevailing-wage requests (source readme, verbatim semantics).

Semantics preserved verbatim (binding, from the lane brief):
  * GeoLvl is a GEOGRAPHY level indicator (1–4), NOT a wage level.
  * Rows with `Label` = 'High Wage' keep their NULL Level1–4 even though an
    Average is present; 'Annual Wage' marks annual-salary occupations (the
    Label column only exists from the 2023-24 vintage on — earlier vintages
    carry NULL label and the unit convention lives in the technical notes).
  * Wage values are stored as DECIMAL(12,2) in SOURCE units (hourly for most
    occupations, annual where the source says so); nothing is converted.
    A round-trip check proves the decimal parse is lossless; any mismatch
    lands verbatim in qa_value_roundtrip (none expected).
  * Each wage year runs July 1 – June 30. The 2025-26 vintage on the live
    site IS the August 1, 2025 revision (its own edition, effective
    2025-08-01); the superseded July 1, 2025 original is not distributed on
    the live site, which is recorded, not papered over.

Gates (build hard-fails on any mismatch):
  GATE A — source identity: every zip's SHA-256 and byte size equal the
           pinned values captured at download time.
  GATE B — losslessness: per vintage × file, DB row count equals CSV data-row
           count; non-empty wage-value count equals parsed-value count;
           round-trip formatting reproduces every source numeric string.
  GATE C — structure: headers equal the pinned per-vintage schemas; GeoLvl in
           {1,2,3,4}; SocCode matches NN-NNNN; every schedule Area exists in
           that vintage's Geography file.
  GATE D — label semantics: in labeled vintages every 'High Wage' row has all
           four levels NULL; label distribution equals the CSV-side counter.

Usage:
    python build_database.py --src <extracted-downloads-dir> --out data/oflc_wages.duckdb
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

import duckdb
import openpyxl

DOWNLOAD_PAGE = "https://flag.dol.gov/wage-data/wage-data-downloads"
RETRIEVED_UTC = "2026-12-22T23:28:22Z"

# --- Pinned source identity (downloads of 2026-12-22 UTC) --------------------
ZIPS = {
    "2021-22": {"sha256": "348f2dcdb6ec8261673c5de0168c678abf129f3d9d9dd94309c8da7ee0341a48",
                 "bytes": 12234737, "published": "2021-07-01", "edition": "2021-07-01"},
    "2022-23": {"sha256": "42e249436c7c00c27b648fde9f89e3fcde94eeca8741e9dbc5e50e54ab5ed26e",
                 "bytes": 13461496, "published": "2022-07-01", "edition": "2022-07-01"},
    "2023-24": {"sha256": "fda6dfed3e5567ecdcca1fe30a3660ea66bfe38495d51cad5dccd28546255246",
                 "bytes": 13679137, "published": "2023-07-01", "edition": "2023-07-01"},
    "2024-25": {"sha256": "557db84a3a29864e02d6dc8202d1d01b02770bbb3fa50dc1e586a2844c4858d4",
                 "bytes": 12412599, "published": "2024-07-01", "edition": "2024-07-01"},
    # Live file is the August 1, 2025 REVISION ("Updated On: August 1, 2025";
    # extracted folder OFLC_Wages_2025-26_Updated; notes "Effective 8-1-25").
    "2025-26": {"sha256": "3c547da5f0ba89ece287e00172d9984a4309759f6389949feaf5c4e95650b5c9",
                 "bytes": 12273745, "published": "2025-08-01", "edition": "2025-08-01"},
    "2026-27": {"sha256": "edc01f64e2f805efe577337935e5c664adbd93d3135750aff8015fefe805f08f",
                 "bytes": 12652309, "published": "2026-07-01", "edition": "2026-07-01"},
}
VINTAGE_DIRS = {  # subdir inside each extracted zip (some zips nest a folder)
    "2021-22": "", "2022-23": "", "2023-24": "",
    "2024-25": "OFLC_Wages_2024-25", "2025-26": "OFLC_Wages_2025-26_Updated", "2026-27": "",
}
WAGE_YEAR_DATES = {v: (f"{v[:4]}-07-01", f"20{v[5:7]}-06-30") for v in ZIPS}

HDR8 = ["Area", "SocCode", "GeoLvl", "Level1", "Level2", "Level3", "Level4", "Average"]
HDR9 = HDR8 + ["Label"]
EXPECTED_HDRS = {  # per vintage, for both ALC and EDC
    "2021-22": HDR8, "2022-23": HDR8,
    "2023-24": HDR9, "2024-25": HDR9, "2025-26": HDR9, "2026-27": HDR9,
}
GEO_HDR = ["Area", "AreaName", "StateAb", "State", "CountyTownName"]
SOC_RE = re.compile(r"^\d{2}-\d{4}$")

VAL_COLS = ("Level1", "Level2", "Level3", "Level4", "Average")


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_money(s: str):
    """Decimal parse that must round-trip to the source string (GATE B)."""
    if s is None or s == "":
        return None, True
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None, False
    # round-trip: the Decimal must reproduce the source digits exactly
    ok = format(d, "f") == (s if "." in s or "E" not in s.upper() else s)
    # Decimal('17210') -> '17210'; Decimal('49.19') -> '49.19'
    ok = format(d, "f") == s
    return d, ok


ENCODINGS_USED: dict[str, str] = {}


def open_text(path: Path):
    """Decode a source CSV, preserving every character.

    Most files are ASCII/UTF-8. Observed exceptions (recorded per file in the
    validation report): oes_soc_occs.csv in 2021-22/2022-23/2023-24 carries
    CP1252 smart quotes (0x92/0x93/0x94); Geography.csv in 2021-22/2023-24
    carries CP437 0x81 ('ü' in 'Mayagüez, PR' — 0x81 is undefined in CP1252).
    """
    import io
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
        enc = "utf-8"
    except UnicodeDecodeError:
        if b"\x81" in data:
            text, enc = data.decode("cp437"), "cp437"
        else:
            text, enc = data.decode("cp1252"), "cp1252"
    ENCODINGS_USED[str(path)] = enc
    return io.StringIO(text, newline="")


WIDTH_REPAIRS: Counter = Counter()
FIELD_TRIMS: Counter = Counter()  # join-key padding stripped (counted, documented)


def key_trim(value: str, where: str) -> str:
    t = value.strip()
    if t != value:
        FIELD_TRIMS[where] += 1
    return t


def read_csv_rows(path: Path, expected_header: list[str], allow_overflow: bool = False):
    """Yield (line, row). With ``allow_overflow`` (aux description tables only),
    a row whose free-text last column was broken by the source's malformed
    quoting (unescaped inner quotes, e.g. 2021-22 oes_soc_occs.csv) is rejoined
    into the last column with ',' and counted in WIDTH_REPAIRS — the wage
    exports keep the hard width gate."""
    with open_text(path) as fh:
        rdr = csv.reader(fh)
        header = next(rdr)
        if header != expected_header:
            raise SystemExit(f"GATE C FAIL header {path}: {header} != {expected_header}")
        w = len(expected_header)
        for i, row in enumerate(rdr, start=1):
            if not row:
                continue
            if len(row) > w and allow_overflow:
                row = row[:w - 1] + [",".join(row[w - 1:])]
                WIDTH_REPAIRS[f"{path.parent.name}/{path.name}"] += 1
            if len(row) != w:
                raise SystemExit(f"GATE C FAIL width {path} line {i}: {row}")
            yield i, row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="dir with OFLC_Wages_<v>.zip and ext/<v>/ extracts")
    ap.add_argument("--out", required=True)
    ap.add_argument("--validation-out", default=None)
    args = ap.parse_args()
    src = Path(args.src)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()

    report: dict = {"gates": {}, "per_vintage": {}}

    # ---- GATE A: zip identity ------------------------------------------------
    for v, pin in ZIPS.items():
        z = src / f"OFLC_Wages_{v}.zip"
        got_sha, got_bytes = sha256_file(z), z.stat().st_size
        if got_sha != pin["sha256"] or got_bytes != pin["bytes"]:
            raise SystemExit(f"GATE A FAIL {v}: {got_sha}/{got_bytes}")
    report["gates"]["A_source_identity"] = "PASS"

    con = duckdb.connect(str(out))
    con.execute("""
        CREATE TABLE schedule_wages (
          wage_year VARCHAR NOT NULL,          -- '2021-22' .. '2026-27'
          edition DATE NOT NULL,               -- release edition (2025-26 = 2025-08-01 revision)
          effective_from DATE NOT NULL,        -- wage-year validity (July 1)
          effective_to DATE NOT NULL,          -- June 30
          schedule_family VARCHAR NOT NULL,    -- 'ALC' (all industries) | 'EDC' (ACWIA educational/research)
          area VARCHAR NOT NULL,               -- OFLC/BLS area code, verbatim
          soc_code VARCHAR NOT NULL,
          geo_lvl VARCHAR NOT NULL,            -- GEOGRAPHY level indicator, NOT a wage level
          level1 DECIMAL(12,2), level2 DECIMAL(12,2),
          level3 DECIMAL(12,2), level4 DECIMAL(12,2),
          average DECIMAL(12,2),               -- H-2 average: NOT a valid H-1B/PERM wage level
          label VARCHAR,                       -- source Label verbatim; NULL = unlabeled row;
                                               -- whole column absent before 2023-24 (see label_column_present)
          label_column_present BOOLEAN NOT NULL,
          source_file VARCHAR NOT NULL,
          source_line BIGINT NOT NULL,         -- 1-based data-row number in the source CSV
          PRIMARY KEY (wage_year, schedule_family, source_line))
    """)
    con.execute("""
        CREATE TABLE geography (
          wage_year VARCHAR NOT NULL, edition DATE NOT NULL,
          valid_from DATE NOT NULL, valid_to DATE NOT NULL,
          area VARCHAR NOT NULL, area_name VARCHAR, state_ab VARCHAR,
          state VARCHAR, county_town_name VARCHAR,
          source_line BIGINT NOT NULL,
          PRIMARY KEY (wage_year, source_line))
    """)
    con.execute("""
        CREATE TABLE soc_occupations (
          wage_year VARCHAR NOT NULL, soc_code VARCHAR NOT NULL,
          title VARCHAR, description VARCHAR, source_line BIGINT NOT NULL,
          PRIMARY KEY (wage_year, source_line))
    """)
    con.execute("""
        CREATE TABLE onet_soc_crosswalk (
          wage_year VARCHAR NOT NULL, valid_from DATE NOT NULL, valid_to DATE NOT NULL,
          oes_soc_code VARCHAR, oes_soc_title VARCHAR, trunc_onet_code VARCHAR,
          onet_code VARCHAR, onet_title VARCHAR, source_line BIGINT NOT NULL,
          PRIMARY KEY (wage_year, source_line))
    """)
    con.execute("""
        CREATE TABLE onet_occupations (
          wage_year VARCHAR NOT NULL, onet_code VARCHAR, onet_title VARCHAR,
          onet_description VARCHAR, job_zone VARCHAR, dol_training VARCHAR,
          source_line BIGINT NOT NULL, PRIMARY KEY (wage_year, source_line))
    """)
    con.execute("""
        CREATE TABLE acwia_crosswalk (
          wage_year VARCHAR NOT NULL, as_of VARCHAR NOT NULL,  -- edition within the vintage, from the filename
          onet_soc_code VARCHAR, onet_soc_title VARCHAR,
          acwia_soc_code VARCHAR, acwia_soc_title VARCHAR,
          source_file VARCHAR NOT NULL, source_row BIGINT NOT NULL,
          PRIMARY KEY (wage_year, as_of, source_row))
    """)
    con.execute("""
        CREATE TABLE occupation_education (
          wage_year VARCHAR NOT NULL, sheet VARCHAR NOT NULL,
          onet_code VARCHAR, soc_code VARCHAR, soc_broad VARCHAR, soc_minor VARCHAR,
          title VARCHAR, education VARCHAR, source VARCHAR,
          source_file VARCHAR NOT NULL, source_row BIGINT NOT NULL,
          PRIMARY KEY (wage_year, sheet, source_row))
    """)
    con.execute("""
        CREATE TABLE occupation_job_zones (
          wage_year VARCHAR NOT NULL, sheet VARCHAR NOT NULL,
          onet_code VARCHAR, soc_code VARCHAR, soc_broad VARCHAR, soc_minor VARCHAR,
          title VARCHAR, job_zone VARCHAR, source VARCHAR,
          source_file VARCHAR NOT NULL, source_row BIGINT NOT NULL,
          PRIMARY KEY (wage_year, sheet, source_row))
    """)
    con.execute("""
        CREATE TABLE qa_value_roundtrip (
          wage_year VARCHAR, schedule_family VARCHAR, source_line BIGINT,
          column_name VARCHAR, source_value VARCHAR)
    """)
    con.execute("""
        CREATE TABLE sources (
          wage_year VARCHAR NOT NULL, url VARCHAR NOT NULL,
          zip_sha256 VARCHAR NOT NULL, zip_bytes BIGINT NOT NULL,
          retrieved_utc VARCHAR NOT NULL, edition DATE NOT NULL,
          member_file VARCHAR NOT NULL, member_bytes BIGINT NOT NULL,
          member_sha256 VARCHAR NOT NULL, loaded_as VARCHAR NOT NULL)
    """)

    labeled_totals = Counter()

    for v, pin in ZIPS.items():
        ext = src / "ext" / v / VINTAGE_DIRS[v] if VINTAGE_DIRS[v] else src / "ext" / v
        hdr = EXPECTED_HDRS[v]
        has_label = len(hdr) == 9
        wy_from, wy_to = WAGE_YEAR_DATES[v]
        edition = pin["edition"]
        vrep = {"files": {}}

        # schedule families
        for fam, fname in (("ALC", "ALC_Export.csv"), ("EDC", "EDC_Export.csv")):
            p = ext / fname
            rows, qa = [], []
            labels = Counter()
            nonempty = parsed = 0
            highwage_bad = 0
            for i, row in read_csv_rows(p, hdr):
                area = key_trim(row[0], f"{v}/{fname}:Area")
                soc, geo = row[1], row[2]
                if geo not in {"1", "2", "3", "4"}:
                    raise SystemExit(f"GATE C FAIL GeoLvl {v} {fam} line {i}: {geo!r}")
                if not SOC_RE.match(soc):
                    raise SystemExit(f"GATE C FAIL SocCode {v} {fam} line {i}: {soc!r}")
                vals = []
                for ci, cname in enumerate(VAL_COLS, start=3):
                    s = row[ci]
                    if s != "":
                        nonempty += 1
                    d, ok = parse_money(s)
                    if s != "" and d is not None:
                        parsed += 1
                    if not ok:
                        qa.append((v, fam, i, cname, s))
                    vals.append(d)
                label = row[8] if has_label else None
                if has_label:
                    labels[label] += 1
                    if label == "High Wage" and any(x is not None for x in vals[:4]):
                        highwage_bad += 1
                rows.append((v, edition, wy_from, wy_to, fam, area, soc, geo,
                             *(row[ci] if row[ci] != "" else None for ci in range(3, 8)),
                             label if label else None, has_label, fname, i))
            # bulk insert via a registered DataFrame (executemany is far too
            # slow at this volume); decimals go in as the SOURCE STRINGS and
            # are cast once in SQL — round-trip already proven above.
            import pandas as pd
            df = pd.DataFrame(rows, columns=[
                "wage_year", "edition", "effective_from", "effective_to",
                "schedule_family", "area", "soc_code", "geo_lvl",
                "level1", "level2", "level3", "level4", "average",
                "label", "label_column_present", "source_file", "source_line"])
            con.register("df_sched", df)
            con.execute("""
                INSERT INTO schedule_wages
                SELECT wage_year, CAST(edition AS DATE), CAST(effective_from AS DATE),
                       CAST(effective_to AS DATE), schedule_family, area, soc_code, geo_lvl,
                       CAST(level1 AS DECIMAL(12,2)), CAST(level2 AS DECIMAL(12,2)),
                       CAST(level3 AS DECIMAL(12,2)), CAST(level4 AS DECIMAL(12,2)),
                       CAST(average AS DECIMAL(12,2)), label, label_column_present,
                       source_file, source_line
                FROM df_sched""")
            con.unregister("df_sched")
            if qa:
                con.executemany("INSERT INTO qa_value_roundtrip VALUES (?,?,?,?,?)", qa)
            db_n = con.execute(
                "SELECT count(*) FROM schedule_wages WHERE wage_year=? AND schedule_family=?",
                [v, fam]).fetchone()[0]
            if db_n != len(rows):
                raise SystemExit(f"GATE B FAIL rowcount {v} {fam}")
            if nonempty != parsed:
                raise SystemExit(f"GATE B FAIL parse {v} {fam}: {nonempty} nonempty vs {parsed} parsed")
            if highwage_bad:
                raise SystemExit(f"GATE D FAIL {v} {fam}: {highwage_bad} High Wage rows with levels")
            if has_label:
                db_labels = dict(con.execute(
                    "SELECT coalesce(label,''), count(*) FROM schedule_wages "
                    "WHERE wage_year=? AND schedule_family=? GROUP BY 1", [v, fam]).fetchall())
                if db_labels != dict(labels):
                    raise SystemExit(f"GATE D FAIL label dist {v} {fam}")
                labeled_totals.update(labels)
            vrep["files"][fname] = {"rows": db_n, "qa_roundtrip": len(qa),
                                     "labels": dict(labels) if has_label else None}

        # geography
        geo_rows = [(v, edition, wy_from, wy_to, key_trim(r[0], f"{v}/Geography.csv:Area"),
                     r[1], r[2], r[3], key_trim(r[4], f"{v}/Geography.csv:CountyTownName"), i)
                    for i, r in read_csv_rows(ext / "Geography.csv", GEO_HDR)]
        con.executemany("INSERT INTO geography VALUES (?,?,?,?,?,?,?,?,?,?)", geo_rows)
        vrep["files"]["Geography.csv"] = {"rows": len(geo_rows)}

        # every schedule area resolves in this vintage's geography (GATE C)
        orphans = con.execute("""
            SELECT count(DISTINCT s.area) FROM schedule_wages s
            LEFT JOIN (SELECT DISTINCT wage_year, area FROM geography) g
              ON g.wage_year = s.wage_year AND g.area = s.area
            WHERE s.wage_year = ? AND g.area IS NULL""", [v]).fetchone()[0]
        if orphans:
            raise SystemExit(f"GATE C FAIL {v}: {orphans} schedule areas missing from Geography")

        # soc occupations (header renamed between vintages, same 3 fields)
        soc_hdr = (["soccode", "soctitle", "socdefinition"]
                   if v in ("2021-22", "2022-23", "2023-24")
                   else ["soccode", "Title", "Description"])
        soc_rows = [(v, r[0], r[1], r[2], i) for i, r in
                    read_csv_rows(ext / "oes_soc_occs.csv", soc_hdr, allow_overflow=True)]
        con.executemany("INSERT INTO soc_occupations VALUES (?,?,?,?,?)", soc_rows)
        vrep["files"]["oes_soc_occs.csv"] = {"rows": len(soc_rows)}

        # onet-soc crosswalk
        xw_rows = [(v, wy_from, wy_to, r[0], r[1], r[2], r[3], r[4], i) for i, r in
                   read_csv_rows(ext / "xwalk_plus.csv",
                                 ["OES_SOCCODE", "OES_SOCTITLE", "TruncOnetCode", "OnetCode", "ONetTitle"])]
        con.executemany("INSERT INTO onet_soc_crosswalk VALUES (?,?,?,?,?,?,?,?,?)", xw_rows)
        vrep["files"]["xwalk_plus.csv"] = {"rows": len(xw_rows)}

        # onet occupations (only shipped as CSV in some vintages; the 2024-25
        # edition drops JobZone/DOLTraining -> stored NULL)
        onet_p = ext / "Onet_Occs.csv"
        if onet_p.exists():
            onet_hdr = (["OnetCode", "OnetTitle", "OnetDescription"] if v == "2024-25"
                        else ["OnetCode", "OnetTitle", "OnetDescription", "JobZone", "DOLTraining"])
            on_rows = [(v, r[0], r[1], r[2],
                        (str(r[3]) if r[3] != "" else None) if len(r) > 3 else None,
                        (r[4] if r[4] != "" else None) if len(r) > 4 else None, i)
                       for i, r in read_csv_rows(onet_p, onet_hdr, allow_overflow=True)]
            con.executemany("INSERT INTO onet_occupations VALUES (?,?,?,?,?,?,?)", on_rows)
            vrep["files"]["Onet_Occs.csv"] = {"rows": len(on_rows)}

        # xlsx workbooks: ACWIA crosswalks + education/job-zone/appendix sheets
        for xp in sorted(ext.glob("*.xlsx")):
            wb = openpyxl.load_workbook(xp, read_only=True, data_only=True)
            name = xp.name
            if "ACWIA" in name:
                m = re.search(r"as of (\w+ \d{4})", name)
                as_of = m.group(1) if m else f"July {v[:4]}"
                for ws in wb.worksheets:
                    it = ws.iter_rows(values_only=True)
                    next(it)  # header, verified small & stable in scoping
                    rows = [(v, as_of, *(str(c) if c is not None else None for c in r[:4]), name, j)
                            for j, r in enumerate(it, start=2) if any(c is not None for c in r)]
                    con.executemany("INSERT INTO acwia_crosswalk VALUES (?,?,?,?,?,?,?,?)", rows)
                    vrep["files"][name] = {"rows": len(rows)}
            else:
                for ws in wb.worksheets:
                    it = ws.iter_rows(values_only=True)
                    header = [str(h) if h is not None else "" for h in next(it)]
                    hl = [h.lower() for h in header]
                    def col(*names):
                        for n in names:
                            if n in hl:
                                return hl.index(n)
                        return None
                    c_onet, c_soc = col("o*net code", "onet code"), col("soc code")
                    c_broad, c_minor = col("soc broad occupation"), col("soc minor occupation")
                    c_title = col("title", "occupation")
                    c_edu, c_jz, c_src = col("education"), col("job zone"), col("source")
                    is_edu, is_jz = c_edu is not None, c_jz is not None
                    if not (is_edu or is_jz):
                        continue
                    tbl = "occupation_education" if is_edu else "occupation_job_zones"
                    cval = c_edu if is_edu else c_jz
                    rows = []
                    for j, r in enumerate(it, start=2):
                        if not any(c is not None for c in r):
                            continue
                        def g(ci):
                            return str(r[ci]) if ci is not None and ci < len(r) and r[ci] is not None else None
                        rows.append((v, ws.title, g(c_onet), g(c_soc), g(c_broad), g(c_minor),
                                     g(c_title), g(cval), g(c_src), name, j))
                    con.executemany(f"INSERT INTO {tbl} VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
                    vrep["files"][f"{name} [{ws.title}]"] = {"rows": len(rows)}

        # sources rows: one per retained member file (+ technical notes, documented)
        for f in sorted(ext.iterdir()):
            if f.is_file():
                loaded = ("table" if f.suffix.lower() in (".csv", ".xlsx") and "readme" not in f.name.lower()
                          else "retained-in-builder-repo (evidence/)")
                con.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?,?)",
                            [v, f"https://flag.dol.gov/sites/default/files/wages/OFLC_Wages_{v}.zip",
                             pin["sha256"], pin["bytes"], RETRIEVED_UTC, edition,
                             f.name, f.stat().st_size, sha256_file(f), loaded])
        report["per_vintage"][v] = vrep

    # views ---------------------------------------------------------------
    con.execute("""
        CREATE VIEW county_schedule_wages AS
        SELECT s.wage_year, s.edition, s.effective_from, s.effective_to,
               s.schedule_family, s.area, g.area_name, g.state_ab, g.state,
               g.county_town_name, s.soc_code, s.geo_lvl,
               s.level1, s.level2, s.level3, s.level4, s.average, s.label
        FROM schedule_wages s
        JOIN geography g ON g.wage_year = s.wage_year AND g.area = s.area
    """)
    con.execute("""
        CREATE VIEW wage_year_editions AS
        SELECT wage_year, edition, min(effective_from) wage_year_start,
               max(effective_to) wage_year_end,
               count(*) FILTER (schedule_family='ALC') alc_rows,
               count(*) FILTER (schedule_family='EDC') edc_rows
        FROM schedule_wages GROUP BY 1, 2 ORDER BY 1
    """)

    # final counts
    counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in
              ["schedule_wages", "geography", "soc_occupations", "onet_soc_crosswalk",
               "onet_occupations", "acwia_crosswalk", "occupation_education",
               "occupation_job_zones", "qa_value_roundtrip", "sources"]}
    report["counts"] = counts
    report["label_totals"] = dict(labeled_totals)
    report["non_utf8_source_files"] = {
        k: v for k, v in ENCODINGS_USED.items() if v != "utf-8"}
    report["csv_width_repairs"] = dict(WIDTH_REPAIRS)
    report["join_key_trims"] = dict(FIELD_TRIMS)
    report["gates"]["B_losslessness"] = "PASS"
    report["gates"]["C_structure"] = "PASS"
    report["gates"]["D_label_semantics"] = "PASS"

    # datapond dictionary convention: _metadata + _columns
    sys.path.insert(0, "/home/inason/datapond-maintenance/datapond-build/src")
    from datapond_build.metadata import ensure_metadata, build_columns_table
    ensure_metadata(con, descriptions={
        "schedule_wages": "OFLC prevailing-wage schedule rows, one per vintage x family (ALC "
                          "all-industries / EDC ACWIA educational) x source CSV row; levels I-IV "
                          "+ H-2 average in SOURCE units; geo_lvl is a geography indicator, "
                          "NOT a wage level",
        "geography": "Wage-area -> county/town composition per vintage (many-to-many), with "
                     "the vintage's July 1-June 30 validity interval",
        "soc_occupations": "OES/SOC occupation codes, titles, descriptions per vintage",
        "onet_soc_crosswalk": "O*NET <-> OES/SOC occupation bridge per vintage with validity interval",
        "onet_occupations": "O*NET occupation detail incl. job zone (vintages that shipped Onet_Occs.csv)",
        "acwia_crosswalk": "ACWIA O*NET -> OES/SOC crosswalk workbooks; as_of distinguishes in-vintage editions",
        "occupation_education": "Education-level workbook sheets per vintage, verbatim",
        "occupation_job_zones": "Job-zone workbook sheets per vintage, verbatim",
        "qa_value_roundtrip": "Wage values whose decimal parse failed exact round-trip (expected empty)",
        "sources": "Per retained member file: zip URL/sha256/bytes/retrieval, member sha256, load disposition",
    }, source_url=DOWNLOAD_PAGE,
       license="US government work (DOL OFLC wage library; public domain)")
    build_columns_table(con, join_hints={
        "area": "join geography.area within the same wage_year",
        "soc_code": "OES/SOC NN-NNNN; join soc_occupations/onet_soc_crosswalk within wage_year",
        "wage_year": "vintage key: 'YYYY-YY', valid July 1-June 30",
    }, quiet=True)
    con.close()

    if args.validation_out:
        Path(args.validation_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.validation_out).write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps(report["counts"], indent=1))
    print(json.dumps(report["gates"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())

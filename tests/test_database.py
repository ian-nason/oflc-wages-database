#!/usr/bin/env python3
"""Acceptance tests for data/oflc_wages.duckdb (run after build_database.py).

Independent of the builder: re-derives expectations from the extracted source
CSVs where cheap, and from evidence/validation.json for whole-build counts.

Usage: python tests/test_database.py [--src <downloads-dir>]
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from decimal import Decimal
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent.parent
FAIL = 0


def check(name, cond, detail=""):
    global FAIL
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")
    if not cond:
        FAIL = 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="/home/inason/datapond-scratch/run-20261222-fable/atlas/downloads/oflc")
    args = ap.parse_args()
    src = Path(args.src)

    con = duckdb.connect(str(HERE / "data" / "oflc_wages.duckdb"), read_only=True)
    val = json.loads((HERE / "evidence" / "validation.json").read_text())

    # inventory: 10 base tables, 2 views
    base = {r[0] for r in con.execute(
        "SELECT table_name FROM duckdb_tables() WHERE NOT internal").fetchall()}
    views = {r[0] for r in con.execute(
        "SELECT view_name FROM duckdb_views() WHERE NOT internal").fetchall()}
    check("tables", base == {"schedule_wages", "geography", "soc_occupations",
                             "onet_soc_crosswalk", "onet_occupations", "acwia_crosswalk",
                             "occupation_education", "occupation_job_zones",
                             "qa_value_roundtrip", "sources"}, sorted(base))
    check("views", views == {"county_schedule_wages", "wage_year_editions"}, sorted(views))

    # counts match validation report
    for t, n in val["counts"].items():
        got = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        check(f"count {t}", got == n, f"{got} vs {n}")

    # gates all PASS in the report
    check("gates", all(v == "PASS" for v in val["gates"].values()), val["gates"])

    # roundtrip QA empty
    check("qa_value_roundtrip empty",
          con.execute("SELECT count(*) FROM qa_value_roundtrip").fetchone()[0] == 0)

    # six vintages, both families everywhere
    ed = con.execute("SELECT wage_year, edition, alc_rows, edc_rows "
                     "FROM wage_year_editions ORDER BY wage_year").fetchall()
    check("six vintages", [r[0] for r in ed] ==
          ["2021-22", "2022-23", "2023-24", "2024-25", "2025-26", "2026-27"])
    check("2025-26 is the 2025-08-01 revision",
          str([r[1] for r in ed if r[0] == "2025-26"][0]) == "2025-08-01")
    check("both families populated", all(r[2] > 0 and r[3] > 0 for r in ed))

    # July boundary: effective windows exactly July 1 .. June 30
    bad = con.execute("""
        SELECT count(*) FROM schedule_wages
        WHERE month(effective_from) != 7 OR day(effective_from) != 1
           OR month(effective_to) != 6 OR day(effective_to) != 30
           OR effective_to <= effective_from""").fetchone()[0]
    check("July 1 - June 30 windows", bad == 0, f"{bad} bad rows")

    # High Wage semantics
    hw = con.execute("""
        SELECT count(*) FILTER (level1 IS NOT NULL OR level2 IS NOT NULL
                                OR level3 IS NOT NULL OR level4 IS NOT NULL),
               count(*) FILTER (average IS NULL), count(*)
        FROM schedule_wages WHERE label = 'High Wage'""").fetchone()
    check("High Wage rows: levels NULL", hw[0] == 0, f"{hw[2]} rows, {hw[1]} without average")

    # label column absent before 2023-24
    lp = con.execute("""
        SELECT wage_year, bool_and(label_column_present), count(label)
        FROM schedule_wages GROUP BY 1 ORDER BY 1""").fetchall()
    for wy, present, nlab in lp:
        if wy in ("2021-22", "2022-23"):
            check(f"{wy} no label column", (not present) and nlab == 0)
        else:
            check(f"{wy} label column present", present)

    # geo_lvl domain
    gl = {r[0] for r in con.execute("SELECT DISTINCT geo_lvl FROM schedule_wages").fetchall()}
    check("geo_lvl in 1..4", gl == {"1", "2", "3", "4"}, sorted(gl))

    # every schedule area resolves in same-vintage geography
    orph = con.execute("""
        SELECT count(*) FROM (SELECT DISTINCT wage_year, area FROM schedule_wages) s
        LEFT JOIN (SELECT DISTINCT wage_year, area FROM geography) g USING (wage_year, area)
        WHERE g.area IS NULL""").fetchone()[0]
    check("all areas in geography", orph == 0, f"{orph} orphans")

    # random spot rows vs source CSV, both families, newest vintage
    rng = random.Random(20261222)
    for fam, fname in (("ALC", "ALC_Export.csv"), ("EDC", "EDC_Export.csv")):
        p = src / "ext" / "2026-27" / fname
        with open(p, newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))[1:]
        for _ in range(25):
            i = rng.randrange(len(rows))
            srcrow = rows[i]
            db = con.execute("""
                SELECT area, soc_code, geo_lvl, level1, level2, level3, level4,
                       average, coalesce(label, '')
                FROM schedule_wages
                WHERE wage_year='2026-27' AND schedule_family=? AND source_line=?""",
                [fam, i + 1]).fetchone()
            want = (srcrow[0], srcrow[1], srcrow[2],
                    *[Decimal(x) if x else None for x in srcrow[3:8]], srcrow[8])
            if db != want:
                check(f"spot {fam} line {i+1}", False, f"{db} vs {want}")
                break
        else:
            check(f"spot rows {fam} 2026-27 (25 random)", True)

    con.close()
    print("ALL PASS" if FAIL == 0 else "FAILURES PRESENT")
    return FAIL


if __name__ == "__main__":
    sys.exit(main())

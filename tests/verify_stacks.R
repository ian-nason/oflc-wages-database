#!/usr/bin/env Rscript
# Released-stack verification (R side): open the actual database file with the
# released R duckdb (1.5.5, conda env datapond-r) and run real queries.
# Usage: Rscript tests/verify_stacks.R <path-to-oflc_wages.duckdb>
suppressMessages(library(duckdb))
args <- commandArgs(trailingOnly = TRUE)
con <- dbConnect(duckdb(), dbdir = args[1], read_only = TRUE)
cat("duckdb R package:", as.character(packageVersion("duckdb")), "\n")
print(dbGetQuery(con, "SELECT count(*) AS schedule_rows FROM schedule_wages"))
print(dbGetQuery(con, "SELECT wage_year, edition, alc_rows, edc_rows FROM wage_year_editions ORDER BY wage_year"))
print(dbGetQuery(con, "
  SELECT level2, label FROM county_schedule_wages
  WHERE schedule_family='ALC' AND soc_code='15-1252' AND wage_year='2026-27'
    AND state_ab='CA' AND county_town_name='Santa Clara County' LIMIT 3"))
dbDisconnect(con, shutdown = TRUE)
cat("R STACK OK\n")

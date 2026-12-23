#!/usr/bin/env python3
"""Publish data/oflc_wages.duckdb to Nason/oflc-wages-database.

Uses datapond-build ``publish_release`` (exact-identity release: data +
dictionary + manifest in one commit, card pinned to that revision, every file
hash-verified at the final revision). ``CardSpec.viewer`` defaults to false,
so the published card carries ``viewer: false`` and stays dataset
documentation only.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, "/home/inason/datapond-maintenance/datapond-build/src")
import datapond_build.publish as pub  # noqa: E402


def main() -> int:
    here = Path(__file__).resolve().parent
    spec = pub.load_card_spec(here / "card.yaml")
    source_manifest = json.loads((here / "evidence" / "source-manifest.json").read_text())
    result = pub.publish_release(
        here / "data" / "oflc_wages.duckdb", spec,
        dictionary_path=here / "DICTIONARY.md",
        dataset_id="oflc-wages",
        sources=source_manifest,
        coverage=source_manifest["coverage"],
        build={"command": "python build_database.py --src <downloads-dir> "
                          "--out data/oflc_wages.duckdb --validation-out evidence/validation.json"},
        changelog_path=here / "CHANGELOG.md",
        manifest_out=here / "evidence" / "release-manifest.json",
    )
    print(f"verified revision: {result.revision}")
    print(f"data revision:     {result.data_revision}")
    print(f"attach url:        {result.attach_url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

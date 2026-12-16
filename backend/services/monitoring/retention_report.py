"""Preview monitoring retention against a read-only SQLite database."""

import argparse
import json
import sqlite3
from pathlib import Path

from backend.services.monitoring import rollup, store


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--settings", type=Path, help="JSON file containing retention settings")
    args = parser.parse_args()
    cfg = None
    if args.settings:
        with args.settings.open(encoding="utf-8") as settings_file:
            settings = json.load(settings_file)
        cfg = settings.get("retention", settings)
    uri = args.database.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=5) as conn:
        conn.row_factory = sqlite3.Row
        report = rollup.retention_report(conn, store.now(), cfg)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

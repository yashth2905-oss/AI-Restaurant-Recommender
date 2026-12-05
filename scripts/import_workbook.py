import argparse
import hashlib
from pathlib import Path
from urllib.parse import urlsplit

from openpyxl import load_workbook

from app.catalog import add_evidence, connect, initialize
from app.config import WORKBOOK


def import_workbook(path: Path):
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM imports WHERE digest=?", (digest,)).fetchone():
            return None
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = workbook["Food Spots"]
            rows = sheet.values
            headers = next(rows)
            required = {"City", "Places", "Food Item", "Veg", "Non-Veg",
                        "Source", "Source URL", "Menu Match Status"}
            if not required.issubset(headers):
                raise ValueError("The Food Spots sheet is missing required columns.")
            count = 0
            for row in rows:
                values = dict(zip(headers, row))
                if not values.get("Places"):
                    continue
                city, venue, dish = (str(values.get(column) or "").strip()
                                     for column in ("City", "Places", "Food Item"))
                if not city or not dish:
                    raise ValueError(f"Missing city or food item for workbook venue {venue!r}.")
                vegetarian = {(1, 0): True, (0, 1): False}.get(
                    (values.get("Veg"), values.get("Non-Veg"))
                )
                url = str(values.get("Source URL") or "").strip()
                if urlsplit(url).scheme not in {"http", "https"}:
                    url = ""
                add_evidence(
                    db, city=city, venue=venue, dish=dish, vegetarian=vegetarian,
                    source=str(values.get("Source") or "User-provided workbook"), url=url,
                    detail=str(values.get("Menu Match Status") or "Workbook candidate"),
                )
                count += 1
            if not count:
                raise ValueError("The Food Spots worksheet has no venue rows.")
            db.execute("INSERT INTO imports VALUES (?)", (digest,))
            return count
        finally:
            workbook.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Import the Food Spots workbook into SQLite.")
    parser.add_argument("workbook", nargs="?", type=Path, default=WORKBOOK)
    args = parser.parse_args()
    initialize()
    imported = import_workbook(args.workbook)
    print(f"Read {imported} workbook venue-dish rows." if imported is not None else
          "This workbook was already imported.")

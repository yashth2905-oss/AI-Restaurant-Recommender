import re
import sqlite3
import unicodedata
from contextlib import closing, contextmanager

from app.config import DATABASE

SCHEMA = """
CREATE TABLE IF NOT EXISTS venues (
    id INTEGER PRIMARY KEY,
    city TEXT NOT NULL,
    city_key TEXT NOT NULL,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    UNIQUE (city_key, name_key)
);
CREATE TABLE IF NOT EXISTS dishes (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS venue_dishes (
    venue_id INTEGER REFERENCES venues(id),
    dish_id INTEGER REFERENCES dishes(id),
    vegetarian INTEGER,
    price_inr INTEGER,
    lesser_known INTEGER,
    PRIMARY KEY (venue_id, dish_id)
);
CREATE TABLE IF NOT EXISTS evidence (
    venue_id INTEGER NOT NULL,
    dish_id INTEGER NOT NULL,
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    detail TEXT NOT NULL,
    reviewer_checked INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (venue_id, dish_id) REFERENCES venue_dishes(venue_id, dish_id),
    UNIQUE (venue_id, dish_id, source, url, detail, reviewer_checked)
);
CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY,
    city TEXT NOT NULL,
    venue TEXT NOT NULL,
    dish TEXT NOT NULL,
    source_url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected')),
    review_note TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS imports (digest TEXT PRIMARY KEY);
CREATE INDEX IF NOT EXISTS venues_city ON venues(city_key);
CREATE INDEX IF NOT EXISTS venue_dishes_dish ON venue_dishes(dish_id);
"""


def key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def search_key(value: str) -> str:
    return "".join(ch for ch in key(value) if not ch.isspace() and ch not in "-‐‑–—")


def mention_key(value: str) -> str:
    # Preserve combining marks in dish and city names written in Indic scripts.
    return "".join(
        char for char in key(value)
        if char.isalnum() or unicodedata.category(char).startswith("M")
    )


def mentions(label: str, query: str) -> bool:
    target = mention_key(label)
    if not target:
        return False
    words = re.findall(r"[^\s,;:!?/]+", key(query))
    for start in range(len(words)):
        candidate = ""
        for word in words[start:]:
            candidate += mention_key(word)
            if candidate == target:
                return True
            if len(candidate) >= len(target):
                break
    return False


@contextmanager
def connect():
    with closing(sqlite3.connect(DATABASE, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            yield db


def initialize():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.executescript(SCHEMA)


def add_evidence(db, *, city, venue, dish, vegetarian, source, url, detail, reviewed=False,
                 price_inr=None, lesser_known=None):
    city_key, venue_key, dish_key = key(city), key(venue), search_key(dish)
    db.execute("INSERT OR IGNORE INTO venues(city, city_key, name, name_key) VALUES (?, ?, ?, ?)",
               (city, city_key, venue, venue_key))
    venue_id = db.execute(
        "SELECT id FROM venues WHERE city_key=? AND name_key=?", (city_key, venue_key)
    ).fetchone()[0]
    db.execute("INSERT OR IGNORE INTO dishes(name, name_key) VALUES (?, ?)", (dish, dish_key))
    dish_id = db.execute("SELECT id FROM dishes WHERE name_key=?", (dish_key,)).fetchone()[0]
    db.execute(
        """INSERT INTO venue_dishes VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(venue_id, dish_id) DO UPDATE
           SET vegetarian=CASE WHEN ? THEN coalesce(excluded.vegetarian, venue_dishes.vegetarian)
                               ELSE coalesce(venue_dishes.vegetarian, excluded.vegetarian) END,
               price_inr=coalesce(excluded.price_inr, venue_dishes.price_inr),
               lesser_known=coalesce(excluded.lesser_known, venue_dishes.lesser_known)""",
        (venue_id, dish_id, vegetarian, price_inr, lesser_known, reviewed),
    )
    db.execute("INSERT OR IGNORE INTO evidence VALUES (?, ?, ?, ?, ?, ?)",
               (venue_id, dish_id, source, url, detail, reviewed))


def cities():
    with connect() as db:
        return [row[0] for row in db.execute(
            "SELECT MIN(city) FROM venues GROUP BY city_key ORDER BY city_key"
        )]


def dishes(city):
    with connect() as db:
        return [row[0] for row in db.execute(
            """SELECT DISTINCT d.name FROM dishes d
               JOIN venue_dishes vd ON vd.dish_id=d.id
               JOIN venues v ON v.id=vd.venue_id
               WHERE v.city_key=? ORDER BY d.name COLLATE NOCASE""",
            (key(city),),
        )]


def candidates(city, dish, vegetarian, max_price_inr, prefer_lesser_known):
    with connect() as db:
        rows = db.execute(
            """SELECT v.id, v.name, v.city, d.name AS dish, vd.vegetarian,
                      vd.price_inr, vd.lesser_known,
                      e.source, e.url, e.detail, e.reviewer_checked
               FROM venue_dishes vd JOIN venues v ON v.id=vd.venue_id
               JOIN dishes d ON d.id=vd.dish_id
               JOIN evidence e ON e.venue_id=v.id AND e.dish_id=d.id
               WHERE v.city_key=? AND d.name_key=?
                 AND (? IS NULL OR vd.vegetarian=?)
                 AND (? IS NULL OR vd.price_inr<=?)
               ORDER BY CASE WHEN ? AND vd.lesser_known=1 THEN 0 ELSE 1 END,
                        e.reviewer_checked DESC, v.name_key, e.source, e.url""",
            (key(city), search_key(dish), vegetarian, vegetarian,
             max_price_inr, max_price_inr, prefer_lesser_known),
        ).fetchall()
    by_venue = {}
    for row in rows:
        result = by_venue.setdefault(row["id"], {
            "id": row["id"], "name": row["name"], "city": row["city"], "dish": row["dish"],
            "vegetarian": None if row["vegetarian"] is None else bool(row["vegetarian"]),
            "price_inr": row["price_inr"],
            "lesser_known": None if row["lesser_known"] is None else bool(row["lesser_known"]),
            "sources": [],
        })
        result["sources"].append({
            "name": row["source"], "url": row["url"] or None,
            "detail": row["detail"], "reviewer_checked": bool(row["reviewer_checked"]),
        })
    return list(by_venue.values())


def restaurant_listings(name, locality, limit):
    with connect() as db:
        rows = db.execute("SELECT id, name, city FROM venues ORDER BY name_key, city_key").fetchall()
    matches = [
        dict(row) for row in rows
        if mentions(name, row["name"]) and (not locality or mentions(locality, row["city"]))
    ]
    matches.sort(key=lambda row: mention_key(row["name"]) != mention_key(name))
    return matches[:limit]


def restaurant_listing(venue_id):
    with connect() as db:
        venue = db.execute("SELECT id, name, city FROM venues WHERE id=?", (venue_id,)).fetchone()
        if venue is None:
            return None
        rows = db.execute(
            """
            SELECT d.name, e.source, e.url
            FROM venue_dishes AS vd JOIN dishes AS d ON vd.dish_id = d.id
            LEFT JOIN evidence AS e ON e.venue_id = vd.venue_id AND e.dish_id = vd.dish_id
            WHERE vd.venue_id = ? ORDER BY d.name, e.source, e.url
            """,
            (venue_id,),
        ).fetchall()
    dishes_at_venue = {}
    for row in rows:
        sources = dishes_at_venue.setdefault(row["name"], [])
        if row["url"]:
            sources.append({"name": row["source"], "url": row["url"], "kind": "workbook"})
    return dict(venue), [{"name": name, "sources": sources} for name, sources in dishes_at_venue.items()]

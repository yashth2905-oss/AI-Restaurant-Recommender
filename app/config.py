import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATABASE = Path(os.getenv("FOOD_SPOTS_DB", ROOT / "data" / "food_spots.sqlite3"))
WORKBOOK = ROOT / "data" / "food_spots.xlsx"
RESTAURANT_EVIDENCE = Path(os.getenv("RESTAURANT_EVIDENCE_FILE", ROOT / "data" / "restaurant_evidence.json"))
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:4b").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
OPENAI_WEB_MODEL = os.getenv("OPENAI_WEB_MODEL", "gpt-5.4-mini")
GOOGLE_PLACES_API_KEY = os.getenv("GOOGLE_PLACES_API_KEY", "").strip()
REVIEWER_API_KEY = os.getenv("REVIEWER_API_KEY", "").strip()

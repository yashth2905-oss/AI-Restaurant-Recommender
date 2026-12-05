from contextlib import asynccontextmanager
from secrets import compare_digest
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import FileResponse, Response
from fastapi.security import APIKeyHeader
from fastapi.staticfiles import StaticFiles

from app import catalog, config, group_dining
from app.recommendations import recommend
from app.restaurants import router as restaurant_router
from app.schemas import RecommendationRequest, RecommendationResponse, ReviewRequest, Submission, SubmissionRequest
from app.swiggy import router as swiggy_router
from scripts.import_workbook import import_workbook


@asynccontextmanager
async def lifespan(_app):
    catalog.initialize()
    if config.WORKBOOK.is_file():
        import_workbook(config.WORKBOOK)
    yield


app = FastAPI(
    title="AI Food Spot Recommender",
    description="Find food spots by city and dish, and submit new candidates for review.",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(group_dining.router)
app.include_router(swiggy_router)
app.include_router(restaurant_router)
web_directory = config.ROOT / "app" / "web"
app.mount("/assets", StaticFiles(directory=web_directory), name="assets")

reviewer_header = APIKeyHeader(name="X-Reviewer-Key", auto_error=False)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(web_directory / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/restaurant", include_in_schema=False)
def restaurant_page():
    return FileResponse(web_directory / "restaurant.html", headers={"Cache-Control": "no-cache"})


def require_reviewer(provided: Annotated[str | None, Depends(reviewer_header)]):
    if not config.REVIEWER_API_KEY:
        raise HTTPException(503, "Configure REVIEWER_API_KEY to enable reviewer access.")
    if provided is None or not compare_digest(provided.encode(), config.REVIEWER_API_KEY.encode()):
        raise HTTPException(401, "A valid reviewer key is required.")


@app.get("/health")
def health():
    with catalog.connect() as db:
        count = db.execute("SELECT count(*) FROM venue_dishes").fetchone()[0]
    return {
        "status": "ok",
        "venue_dish_records": count,
        "provider_keys_configured": {
            "openai": bool(config.OPENAI_API_KEY),
            "google_places": bool(config.GOOGLE_PLACES_API_KEY),
            "reviewer": bool(config.REVIEWER_API_KEY),
        },
    }


@app.get("/cities", response_model=list[str])
def list_cities():
    return catalog.cities()


@app.get("/food-items", response_model=list[str])
def list_food_items(city: Annotated[str, Query(min_length=1, max_length=150)]):
    return catalog.dishes(city)


@app.post("/recommendations", response_model=RecommendationResponse)
def recommendations(
    request: RecommendationRequest, response: Response,
    include_reviews: bool = False, discover_web: bool = False,
):
    """Enable discover_web for live discovery and local Ollama interpretation and ranking."""
    response.headers["Cache-Control"] = "no-store"
    return recommend(request, include_reviews=include_reviews, discover_web=discover_web)


@app.post("/submissions", response_model=Submission, status_code=status.HTTP_201_CREATED)
def submit(request: SubmissionRequest):
    with catalog.connect() as db:
        row = db.execute(
            "INSERT INTO submissions(city, venue, dish, source_url) VALUES (?, ?, ?, ?) RETURNING *",
            (request.city, request.venue, request.dish, str(request.source_url)),
        ).fetchone()
    return dict(row)


@app.get("/admin/submissions", response_model=list[Submission], dependencies=[Depends(require_reviewer)])
def list_submissions(status: Literal["pending", "approved", "rejected"] = "pending"):
    with catalog.connect() as db:
        return [dict(row) for row in db.execute(
            "SELECT * FROM submissions WHERE status=? ORDER BY id", (status,)
        )]


@app.patch("/admin/submissions/{submission_id}", response_model=Submission,
           dependencies=[Depends(require_reviewer)])
def review(submission_id: int, request: ReviewRequest):
    with catalog.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM submissions WHERE id=?", (submission_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Submission does not exist.")
        if row["status"] != "pending":
            raise HTTPException(409, "This submission has already been reviewed.")
        if request.status == "approved":
            catalog.add_evidence(
                db, city=row["city"], venue=request.branch_name or row["venue"], dish=row["dish"],
                vegetarian=request.vegetarian, source=urlsplit(row["source_url"]).hostname,
                url=row["source_url"], detail=request.note, reviewed=True,
                price_inr=request.price_inr, lesser_known=request.lesser_known,
            )
        updated = db.execute(
            "UPDATE submissions SET status=?, review_note=? WHERE id=? RETURNING *",
            (request.status, request.note, submission_id),
        ).fetchone()
    return dict(updated)


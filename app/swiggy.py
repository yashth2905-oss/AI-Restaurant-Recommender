import json
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, ValidationError

from app.catalog import mention_key
from app.schemas import Label

FOOD_URL = "https://mcp.swiggy.com/food"
router = APIRouter(prefix="/swiggy", tags=["Swiggy menu checks"])
oauth_bearer = HTTPBearer(scheme_name="Swiggy OAuth", auto_error=False)


class DeliveryLocation(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class OutletSearch(DeliveryLocation):
    venue: Label


class MenuCheck(DeliveryLocation):
    restaurant_id: Label
    dish: Label


class Outlet(BaseModel):
    id: str
    name: str
    area_name: str | None = None
    distance_km: float | None = None
    delivery_time_minutes: int | None = None


class MenuItem(BaseModel):
    name: str
    in_stock: bool | None


class MenuCheckResult(BaseModel):
    restaurant_id: str
    dish: str
    status: Literal["listed", "unverified"]
    items: list[MenuItem]
    source: Literal["Swiggy"] = "Swiggy"


def auth_error(message):
    return HTTPException(401, message, headers={"WWW-Authenticate": "Bearer"})


def swiggy_token(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(oauth_bearer)]):
    if credentials is None:
        raise auth_error("Supply your Swiggy OAuth access token.")
    # Forward the credential only from this caller to the official Swiggy endpoint.
    return credentials.credentials


SwiggyToken = Annotated[str, Depends(swiggy_token)]


def check_response(response):
    status = response.status_code
    if status in {401, 419}:
        raise auth_error("Swiggy authorization expired or was rejected. Renew your access token.")
    if status == 403:
        raise HTTPException(403, "Swiggy denied access to this tool.")
    if status == 429:
        raise HTTPException(503, "Swiggy is rate limiting requests. Try again shortly.")
    response.raise_for_status()


def rpc_result(response):
    check_response(response)
    payload = response.json()
    error = payload.get("error", {})
    match error.get("code"):
        case -32001:
            raise auth_error("Swiggy authorization expired or was rejected. Renew your access token.")
        case -32003:
            raise HTTPException(403, "Swiggy denied access to this tool.")
        case -32000:
            raise HTTPException(503, "Swiggy is rate limiting requests. Try again shortly.")
    return payload["result"]


def call_food_tool(token, tool: Literal["search_restaurants", "search_menu"], arguments):
    try:
        with httpx.Client(
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
            timeout=5,
        ) as client:
            init = rpc_result(client.post(FOOD_URL, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "food-spot-recommender", "version": "0.1.0"}},
            }))
            protocol = init["protocolVersion"]
            if protocol not in {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}:
                raise ValueError("Unsupported MCP version.")
            client.headers["MCP-Protocol-Version"] = protocol
            check_response(client.post(FOOD_URL, json={
                "jsonrpc": "2.0", "method": "notifications/initialized",
            }))
            result = rpc_result(client.post(FOOD_URL, json={
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            }))
        if result.get("isError"):
            raise ValueError("Swiggy tool failed.")
        envelope = result.get("structuredContent")
        if envelope is None:
            envelope = json.loads(result["content"][0]["text"])
        if envelope.get("success") is not True or not isinstance(envelope.get("data"), dict):
            raise ValueError("Unexpected Swiggy tool response.")
        return envelope["data"]
    except httpx.TimeoutException:
        raise HTTPException(504, "Swiggy did not respond in time.") from None
    except (httpx.HTTPError, ValueError, AttributeError, KeyError, IndexError, TypeError):
        raise HTTPException(502, "Swiggy could not complete this check.") from None


@router.post("/outlets", response_model=list[Outlet], summary="Find open Swiggy outlets to select")
def find_outlets(request: OutletSearch, token: SwiggyToken, response: Response):
    response.headers["Cache-Control"] = "no-store"
    data = call_food_tool(token, "search_restaurants", {
        "query": request.venue, "latitude": request.latitude, "longitude": request.longitude,
    })
    try:
        return [
            Outlet(id=outlet["id"], name=outlet["name"], area_name=outlet.get("areaName"),
                   distance_km=outlet.get("distanceKm"),
                   delivery_time_minutes=outlet.get("deliveryTimeMinutes"))
            for outlet in data["restaurants"]
            if outlet.get("id") and outlet.get("availabilityStatus") == "OPEN"
        ]
    except (ValidationError, TypeError, AttributeError, KeyError):
        raise HTTPException(502, "Swiggy returned an unexpected outlet list.") from None


@router.post("/menu-check", response_model=MenuCheckResult, summary="Check a selected outlet's delivery menu")
def check_menu(request: MenuCheck, token: SwiggyToken, response: Response):
    response.headers["Cache-Control"] = "no-store"
    data = call_food_tool(token, "search_menu", {
        "query": request.dish, "restaurantIdOfAddedItem": request.restaurant_id,
        "latitude": request.latitude, "longitude": request.longitude,
    })
    dish_key = mention_key(request.dish)
    items = []
    try:
        for item in data["items"]:
            outlet_id = item.get("restaurant_id", data.get("restaurantIdOfAddedItem"))
            if outlet_id == request.restaurant_id and dish_key and mention_key(item["name"]) == dish_key:
                stock = item.get("inStock")
                items.append(MenuItem(name=item["name"], in_stock=bool(stock) if stock in (0, 1) else None))
    except (ValidationError, TypeError, AttributeError, KeyError):
        raise HTTPException(502, "Swiggy returned an unexpected menu.") from None
    return MenuCheckResult(
        restaurant_id=request.restaurant_id, dish=request.dish,
        status="listed" if items else "unverified", items=items,
    )

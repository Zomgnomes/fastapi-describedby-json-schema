from typing import Literal, Optional

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from fastapi_describedby_json_schema import (
    PROFILE_URI,
    ROUTE_SCHEMA_REGISTRY,
    SCHEMA_VERSION,
    JsonApiSchemaRouter,
    build_combined_schema,
    register_schema_discovery,
)


class ArticleAttributes(BaseModel):
    title: str = Field(..., min_length=3, max_length=120)
    status: Literal["draft", "published"] = "draft"
    published_at: Optional[str] = None


class ArticleCreateData(BaseModel):
    type: Literal["articles"]
    attributes: ArticleAttributes


class ArticleCreateRequest(BaseModel):
    data: ArticleCreateData


class ArticleUpdateData(BaseModel):
    type: Literal["articles"]
    id: str
    attributes: ArticleAttributes


class ArticleUpdateRequest(BaseModel):
    data: ArticleUpdateData


@pytest.fixture(autouse=True)
def reset_schema_registry():
    """Clears global registry and LRU cache before and after every test."""
    ROUTE_SCHEMA_REGISTRY.clear()
    build_combined_schema.cache_clear()
    yield
    ROUTE_SCHEMA_REGISTRY.clear()
    build_combined_schema.cache_clear()


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    router = JsonApiSchemaRouter(prefix="/articles")

    @router.get("")
    def list_articles():
        return JSONResponse(content={"data": []})

    @router.post("", status_code=201)
    def create_article(payload: ArticleCreateRequest):
        return JSONResponse(content={"data": payload.data.model_dump()})

    @router.get("/{article_id}")
    def get_article(article_id: str):
        return JSONResponse(content={"data": {"type": "articles", "id": article_id}})

    @router.patch("/{article_id}")
    def update_article(article_id: str, payload: ArticleUpdateRequest):
        return JSONResponse(content={"data": payload.data.model_dump()})

    # Read-only endpoint without write methods
    @router.get("/readonly/items")
    def list_readonly():
        return JSONResponse(content={"data": []})

    app.include_router(router)
    register_schema_discovery(app)
    return TestClient(app)


def test_collection_get_injects_describedby_and_profile(client: TestClient):
    res = client.get("/articles")
    assert res.status_code == 200
    assert res.headers["content-type"] == f'application/vnd.api+json; profile="{PROFILE_URI}"'

    body = res.json()
    assert body["jsonapi"]["version"] == "1.1"
    assert PROFILE_URI in body["jsonapi"]["profile"]
    assert body["links"]["describedby"] == {
        "href": "http://testserver/_schemas/articles",
        "type": "application/schema+json",
        "meta": {"schemaVersion": SCHEMA_VERSION},
    }


def test_item_get_resolves_concrete_path_in_describedby(client: TestClient):
    res = client.get("/articles/42")
    assert res.status_code == 200

    body = res.json()
    assert body["links"]["describedby"]["href"] == "http://testserver/_schemas/articles/42"


def test_readonly_get_does_not_inject_describedby(client: TestClient):
    res = client.get("/articles/readonly/items")
    assert res.status_code == 200
    assert "links" not in res.json()


def test_schema_endpoint_returns_post_and_hoisted_defs(client: TestClient):
    res = client.get("/_schemas/articles")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/schema+json"
    assert res.headers["cache-control"] == "public, max-age=3600"

    schema = res.json()
    assert schema["$schema"] == "https://json-schema.org"
    assert schema["$id"] == "http://testserver/_schemas/articles"
    assert "POST" in schema["$defs"]
    assert "PATCH" not in schema["$defs"]
    assert "ArticleAttributes" in schema["$defs"]
    assert "ArticleCreateData" in schema["$defs"]
    assert schema["$defs"]["ArticleCreateData"]["properties"]["attributes"]["$ref"] == "#/$defs/ArticleAttributes"


def test_schema_endpoint_handles_trailing_slash(client: TestClient):
    res = client.get("/_schemas/articles/")
    assert res.status_code == 200
    assert "POST" in res.json()["$defs"]


def test_schema_endpoint_resolves_parameterized_item_path(client: TestClient):
    res = client.get("/_schemas/articles/42")
    assert res.status_code == 200

    schema = res.json()
    assert schema["$id"] == "http://testserver/_schemas/articles/42"
    assert "PATCH" in schema["$defs"]
    assert "POST" not in schema["$defs"]
    assert "ArticleUpdateData" in schema["$defs"]


def test_schema_cache_reused_across_different_item_ids(client: TestClient):
    client.get("/_schemas/articles/1")
    client.get("/_schemas/articles/2")

    cache_info = build_combined_schema.cache_info()
    assert cache_info.hits == 1
    assert cache_info.misses == 1


def test_unregistered_resource_returns_404(client: TestClient):
    res = client.get("/_schemas/unknown")
    assert res.status_code == 404
    assert res.json() == {"detail": "No schema registered for this resource."}

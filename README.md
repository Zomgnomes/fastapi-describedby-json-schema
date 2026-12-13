# fastapi-describedby-json-schema

A FastAPI router and route extension that automatically serves JSON Schema descriptors via `links.describedby` for `{json:api}` v1.1 applications.

It implements the [JSON:API described by JSON Schema Profile (v1)](https://zomgnomes.github.io/jsonapi-describedby-json-schema/v1/) using your existing Pydantic v2 request models as the single source of truth.

## Features

* **Zero-Boilerplate Introspection:** Automatically detects Pydantic v2 request models on `POST`, `PUT`, `PATCH`, and `DELETE` endpoints.
* **Automatic Link Injection:** Enriches matching `GET` responses with `links.describedby` (`type: "application/schema+json"`) and advertises the profile URI in `Content-Type` and `jsonapi.profile`.
* **Unified `$defs` Bundling:** Combines all write schemas for an endpoint into a single Draft 2020-12 JSON Schema under `$defs.<METHOD>`, hoisting shared sub-models to the root `$defs` object.
* **Parameterized Path Support:** Resolves concrete item URLs (such as `/_schemas/items/42`) back to their FastAPI route templates (`/items/{item_id}`) while sharing a single `@lru_cache` entry.

## Installation

Install from PyPI using `uv` or `pip`:

```bash
uv add fastapi-describedby-json-schema
```

```bash
pip install fastapi-describedby-json-schema
```

## Quickstart

Replace FastAPI's `APIRouter` with `JsonApiSchemaRouter` and mount the discovery endpoint on your application with `register_schema_discovery(app)`.

```python
from typing import Literal
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from fastapi_describedby_json_schema import JsonApiSchemaRouter, register_schema_discovery

app = FastAPI()
router = JsonApiSchemaRouter(prefix="/items")

class ItemAttributes(BaseModel):
    name: str = Field(..., min_length=2)

class ItemCreateData(BaseModel):
    type: Literal["items"]
    attributes: ItemAttributes

class ItemCreateRequest(BaseModel):
    data: ItemCreateData

@router.post("", status_code=201)
def create_item(payload: ItemCreateRequest):
    return JSONResponse(content={"data": {"type": "items", "id": "1", **payload.data.model_dump()}})

@router.get("")
def list_items():
    return JSONResponse(content={"data": [{"type": "items", "id": "1", "attributes": {"name": "Widget"}}]})

app.include_router(router)
register_schema_discovery(app)
```

### How It Works

1. **`GET /items`** returns your `{json:api}` payload enriched with `links.describedby.href` pointing to `/_schemas/items`.
2. **`GET /_schemas/items`** returns an `application/schema+json` document containing `$defs.POST` and `$defs.ItemAttributes`.

## License

MIT

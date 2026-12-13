import json
from functools import lru_cache
from typing import Any, Callable, Dict, Type

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel
from starlette.routing import compile_path

PROFILE_URI = "https://zomgnomes.github.io/jsonapi-describedby-json-schema/v1/"
SCHEMA_VERSION = "1.0.0"

# Maps normalized full route paths -> {HTTP_METHOD: PydanticModel}
ROUTE_SCHEMA_REGISTRY: Dict[str, Dict[str, Type[BaseModel]]] = {}


class JsonApiSchemaRoute(APIRoute):
    """Custom APIRoute that registers write Pydantic models and injects describedby links."""

    def __init__(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        super().__init__(path, endpoint, **kwargs)

        # Normalize trailing slashes so '/articles/' and '/articles' share one registry key
        normalized_self_path = f"/{self.path.strip('/')}" if self.path.strip("/") else "/"

        # 1. Introspect write methods during startup/inclusion
        for method in self.methods:
            if method in {"POST", "PUT", "PATCH", "DELETE"} and self.body_field:
                model_type = self.body_field.field_info.annotation
                if isinstance(model_type, type) and issubclass(model_type, BaseModel):
                    ROUTE_SCHEMA_REGISTRY.setdefault(normalized_self_path, {})[method] = model_type

    def get_route_handler(self) -> Callable[[Request], Any]:
        original_route_handler = super().get_route_handler()

        async def custom_route_handler(request: Request) -> Response:
            response = await original_route_handler(request)

            normalized_self_path = f"/{self.path.strip('/')}" if self.path.strip("/") else "/"

            # 2. Enrich JSON:API GET responses if write schemas exist for this path
            if (
                request.method == "GET"
                and normalized_self_path in ROUTE_SCHEMA_REGISTRY
                and isinstance(response, JSONResponse)
            ):
                body = json.loads(response.body)

                # Use the actual requested path (e.g., "articles/1") instead of self.path
                concrete_path = request.url.path.strip("/")
                schema_url = str(
                    request.url_for("get_dynamic_schema", resource_path=concrete_path)
                )

                # Attach JSON:API 1.1 profile metadata
                body.setdefault("jsonapi", {"version": "1.1"})
                profiles = body["jsonapi"].setdefault("profile", [])
                if PROFILE_URI not in profiles:
                    profiles.append(PROFILE_URI)

                # Attach links.describedby pointing to the schema descriptor
                links = body.setdefault("links", {})
                links["describedby"] = {
                    "href": schema_url,
                    "type": "application/schema+json",
                    "meta": {"schemaVersion": SCHEMA_VERSION},
                }

                headers = dict(response.headers)
                headers.pop("content-length", None)
                headers.pop("content-type", None)

                return JSONResponse(
                    content=body,
                    status_code=response.status_code,
                    headers=headers,
                    media_type=f'application/vnd.api+json; profile="{PROFILE_URI}"',
                )

            return response

        return custom_route_handler


class JsonApiSchemaRouter(APIRouter):
    """Drop-in APIRouter replacement that enforces JsonApiSchemaRoute on all endpoints."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("route_class", JsonApiSchemaRoute)
        super().__init__(*args, **kwargs)


def resolve_route_template(concrete_path: str) -> str:
    """Resolves a concrete path (e.g., '/articles/1') to its registered template ('/articles/{article_id}')."""
    if concrete_path in ROUTE_SCHEMA_REGISTRY:
        return concrete_path

    for template_path in ROUTE_SCHEMA_REGISTRY:
        path_regex, _, _ = compile_path(template_path)
        if path_regex.match(concrete_path):
            return template_path

    raise KeyError(concrete_path)


@lru_cache(maxsize=256)
def build_combined_schema(route_path: str) -> Dict[str, Any]:
    """Compiles registered Pydantic models into a Draft 2020-12 JSON Schema with hoisted $defs."""
    method_models = ROUTE_SCHEMA_REGISTRY.get(route_path)
    if not method_models:
        raise KeyError(route_path)

    root_defs: Dict[str, Any] = {}

    for method, model in method_models.items():
        raw_schema = model.model_json_schema(ref_template="#/$defs/{model}")
        nested_defs = raw_schema.pop("$defs", {})
        root_defs.update(nested_defs)
        root_defs[method] = raw_schema

    return {
        "$schema": "https://json-schema.org",
        "title": f"Endpoint Operations for {route_path}",
        "type": "object",
        "$defs": root_defs,
    }


def register_schema_discovery(app: FastAPI, prefix: str = "/_schemas") -> None:
    """Mounts the single catch-all schema endpoint onto the main FastAPI application."""

    @app.get(f"{prefix}/{{resource_path:path}}", name="get_dynamic_schema", include_in_schema=False)
    def get_dynamic_schema(resource_path: str, request: Request) -> JSONResponse:
        cleaned_path = resource_path.strip("/")
        normalized_path = f"/{cleaned_path}" if cleaned_path else "/"
        try:
            template_path = resolve_route_template(normalized_path)
            # Copy cached base schema and attach request-specific $id
            schema_doc = {
                **build_combined_schema(template_path),
                "$id": str(request.url),
            }
        except KeyError:
            raise HTTPException(status_code=404, detail="No schema registered for this resource.")

        return JSONResponse(
            content=schema_doc,
            media_type="application/schema+json",
            headers={"Cache-Control": "public, max-age=3600"},
        )

"""The category each proxy route declares in ``openapi_extra`` under ``x-litellm-route-category``.

Routers get a default category when they are included, and a route that differs from its router declares its own.
"""

from collections.abc import Callable, Iterable, Iterator, Sequence
from copy import copy
from enum import Enum
from typing import Final

from fastapi import APIRouter, FastAPI, params, routing
from fastapi.routing import APIRoute
from starlette.applications import Starlette
from starlette.routing import BaseRoute

ROUTE_CATEGORY_KEY: Final = "x-litellm-route-category"


class RouteCategory(str, Enum):
    MANAGEMENT = "management"
    INFERENCE = "inference"
    AUTH = "auth"
    USER_CREDENTIALS = "user_credentials"
    CALLER_KEY = "caller_key"
    DATAPLANE_LOCAL = "dataplane_local"
    RUNS_CALLER_INPUT = "runs_caller_input"
    CONNECTION_TEST = "connection_test"
    FILE_UPLOAD = "file_upload"
    HEALTH_PROBE = "health_probe"
    PUBLIC = "public"
    LENS = "lens"
    SCIM = "scim"


def route_category(category: RouteCategory) -> dict[str, object]:  # mutable-ok: FastAPI's openapi_extra is a dict
    return {ROUTE_CATEGORY_KEY: category.value}


def category_of(route: BaseRoute) -> RouteCategory | None:
    if not isinstance(route, APIRoute) or route.openapi_extra is None or ROUTE_CATEGORY_KEY not in route.openapi_extra:
        return None
    return RouteCategory(route.openapi_extra[ROUTE_CATEGORY_KEY])


def mark_routes(routes: Iterable[BaseRoute], category: RouteCategory) -> None:
    for route in routes:
        if isinstance(route, APIRoute) and category_of(route) is None:
            route.openapi_extra = {**(route.openapi_extra or {}), **route_category(category)}


def flat_routes(routes: Iterable[BaseRoute]) -> Iterator[BaseRoute]:
    """Expose FastAPI's effective paths and dependencies to LiteLLM's per-route policies."""
    for route in routes:
        if not hasattr(route, "original_router"):
            yield route
            continue
        for context in routing.iter_route_contexts([route]):
            original = context.original_route
            effective = copy(original)
            # FastAPI resolves dependencies, prefixes, and the ASGI handler per inclusion.
            for key in vars(original):
                if hasattr(context, key):
                    setattr(effective, key, getattr(context, key))
            yield effective


def restrict_routes(app: Starlette, allowed: Callable[[BaseRoute], bool]) -> None:
    """Apply the component's policies to existing and subsequently loaded routes."""
    app.state.component_route_filters = (*getattr(app.state, "component_route_filters", ()), allowed)
    app.router.routes = [route for route in flat_routes(app.router.routes) if allowed(route)]


def include_router(
    app: FastAPI,
    router: APIRouter,
    category: RouteCategory | None,
    *,
    prefix: str = "",
    dependencies: Sequence[params.Depends] | None = None,
) -> None:
    start: Final = len(app.router.routes)
    app.include_router(router, prefix=prefix, dependencies=dependencies)
    added: Final = tuple(flat_routes(app.router.routes[start:]))
    app.router.routes[start:] = added
    if category is not None:
        mark_routes(added, category)

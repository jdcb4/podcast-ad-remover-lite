"""Guard JSON parsing before FastAPI constructs request models."""

import json
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute
from starlette.types import Message
from typing_extensions import override

from app.api.v2.errors import api_error

MAX_BODY = 2 * 1024 * 1024


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Duplicate field")
    return values


def _invalid_number(_value: str) -> None:
    raise ValueError("Non-finite number")


class JsonRoute(APIRoute):
    @override
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()
        allowed = {p.alias for p in self.dependant.query_params}
        body_required = bool(self.dependant.body_params)

        async def checked(request: Request) -> Response:
            for value in request.path_params.values():
                if (
                    not isinstance(value, str)
                    or len(value) > 19
                    or not value.isascii()
                    or not value.isdigit()
                    or not (0 < int(value) < 2**63)
                ):
                    return api_error(422)
            query = request.query_params
            if "skip_transcription" in query and query["skip_transcription"] not in {
                "true",
                "false",
            }:
                return api_error(422)
            if set(query) - allowed or len(query.multi_items()) != len(query):
                return api_error(422)
            if (
                body_required
                and request.headers.get("content-type", "").partition(";")[0].strip().lower()
                != "application/json"
            ):
                return api_error(415)
            data = bytearray()
            async for chunk in request.stream():
                if len(chunk) + len(data) > MAX_BODY:
                    return api_error(413)
                data.extend(chunk)
            if not body_required:
                if data:
                    return api_error(422)
                return await handle(request)
            try:
                json.loads(
                    data.decode("utf-8"),
                    object_pairs_hook=_unique_object,
                    parse_constant=_invalid_number,
                )
            except (ValueError, RecursionError):
                return api_error(422)

            sent = False

            async def replay() -> Message:
                nonlocal sent
                if sent:
                    return await request.receive()
                sent = True
                return {"type": "http.request", "body": bytes(data), "more_body": False}

            return await handle(Request(request.scope, receive=replay))

        return checked

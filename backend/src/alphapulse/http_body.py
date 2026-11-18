"""A raw request body read with a size limit, and the problem answers routes give when they
refuse.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import HTTPException, Request, status
from pydantic import BaseModel


class Problem(BaseModel):
    detail: str


def problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {code: {"model": Problem} for code in codes}


def raw_body(
    media_type: str, limit: int, *, what: str = "the file"
) -> Callable[[Request], Awaitable[bytes]]:
    """A dependency for the raw request body, refused before it is read in full when it is too
    large. `what` names the body in refusals.
    """

    async def read(request: Request) -> bytes:
        sent = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if sent != media_type:
            raise HTTPException(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"send {what} as {media_type}"
            )
        too_large = HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"{what} is larger than {limit:,} bytes"
        )
        if int(request.headers.get("content-length") or 0) > limit:
            raise too_large
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > limit:
                raise too_large
        return bytes(body)

    return read

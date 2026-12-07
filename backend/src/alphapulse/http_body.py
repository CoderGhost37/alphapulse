"""A raw request body or a multipart form read with a size limit, and the problem answers
routes give when they refuse.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from email.message import Message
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


@dataclass(frozen=True)
class FormPart:
    content: bytes
    content_type: str | None
    filename: str | None


def _part(segment: bytes) -> tuple[str, FormPart] | None:
    head, separator, content = segment.partition(b"\r\n\r\n")
    if not separator:
        return None
    message = Message()
    for line in head.decode("utf-8", "replace").split("\r\n"):
        header, colon, value = line.partition(":")
        if colon:
            message[header.strip()] = value.strip()
    if message.get_content_disposition() != "form-data":
        return None
    name = message.get_param("name", header="content-disposition")
    filename = message.get_param("filename", header="content-disposition")
    if not isinstance(name, str):
        return None
    content_type = message.get("content-type")
    return name, FormPart(
        content,
        None if content_type is None else str(content_type).split(";")[0].strip().lower(),
        filename if isinstance(filename, str) else None,
    )


def memory_form(limit: int) -> Callable[[Request], Awaitable[dict[str, FormPart]]]:
    """A dependency for a multipart/form-data body, read and split in memory. Starlette's own
    form parser spools a large file to a temporary file on disk, which an upload that must
    never touch disk cannot allow. The body is refused before it is read in full when it is
    too large, and a field sent twice keeps its first value.
    """

    async def read(request: Request) -> dict[str, FormPart]:
        sent = request.headers.get("content-type", "")
        message = Message()
        message["content-type"] = sent
        boundary = message.get_param("boundary")
        if message.get_content_type() != "multipart/form-data" or not isinstance(boundary, str):
            raise HTTPException(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "send the form as multipart/form-data"
            )
        too_large = HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"the form is larger than {limit:,} bytes"
        )
        if int(request.headers.get("content-length") or 0) > limit:
            raise too_large
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > limit:
                raise too_large
        delimiter = b"\r\n--" + boundary.encode("latin-1")
        segments = (b"\r\n" + bytes(body)).split(delimiter)
        if len(segments) < 2 or not segments[-1].startswith(b"--"):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "the form is malformed")
        fields: dict[str, FormPart] = {}
        for segment in segments[1:-1]:
            found = _part(segment.removeprefix(b"\r\n"))
            if found is None:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "the form is malformed")
            fields.setdefault(*found)
        return fields

    return read

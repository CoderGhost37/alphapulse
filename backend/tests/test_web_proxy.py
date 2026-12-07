"""The web container's nginx and the API agree on what reaches the API."""

import re
from pathlib import Path

from alphapulse.cas_api import MAX_FORM_BYTES
from alphapulse.documents_api import MAX_FILE_BYTES

NGINX = Path(__file__).resolve().parents[2] / "frontend" / "nginx.conf"
UNITS = {"": 1, "k": 1024, "m": 1024 * 1024}


def locations() -> dict[str, str]:
    """Each location's match text and the directives inside its braces."""
    found = re.findall(r"location\s+([^{]+?)\s*\{([^}]*)\}", NGINX.read_text())
    return {match: body for match, body in found}


def body_limit(directives: str) -> int | None:
    found = re.search(r"client_max_body_size\s+(\d+)([km]?)\s*;", directives, re.IGNORECASE)
    return int(found[1]) * UNITS[found[2].lower()] if found else None


def test_pdf_uploads_pass_nginx_up_to_the_api_limit_and_no_further() -> None:
    upload = locations()["= /api/documents"]

    assert body_limit(upload) == MAX_FILE_BYTES
    assert re.search(r"proxy_pass\s+\$api\s*;", upload)


def test_a_cas_upload_passes_nginx_up_to_the_api_limit_and_is_never_buffered_to_disk() -> None:
    upload = locations()["= /api/cas/imports"]

    assert body_limit(upload) == MAX_FORM_BYTES
    assert re.search(r"proxy_request_buffering\s+off\s*;", upload)
    assert re.search(r"proxy_pass\s+\$api\s*;", upload)


def test_every_other_route_keeps_the_default_body_limit() -> None:
    raised = [match for match, body in locations().items() if body_limit(body) is not None]

    assert raised == ["= /api/documents", "= /api/cas/imports"]

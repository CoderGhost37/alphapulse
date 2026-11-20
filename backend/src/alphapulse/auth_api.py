"""The login routes, and the two dependencies the app runs every route under: a session for
everything in /api but the four routes here that must work logged out, and a custom header on
every unsafe method so another site cannot make the browser send one.
"""

import math
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from alphapulse import auth
from alphapulse.http_body import problems, raw_body

# A browser sends a custom header cross-origin only after a CORS preflight, which this API
# never grants, so a form or script on another site cannot send it.
CSRF_HEADER = "X-AlphaPulse-CSRF"
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_LOG_IN = "Log in to continue."
_BAD_LOGIN = 'Send JSON of the form {"password": "..."}.'


def require_csrf_header(request: Request) -> None:
    if request.method in _SAFE_METHODS:
        return
    if request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"A request that changes something needs `{CSRF_HEADER}: 1`."
        )


def _now(request: Request) -> datetime:
    now: datetime = request.app.state.clock()
    return now


def _db(request: Request) -> Session:
    return Session(request.app.state.engine)


def _client(request: Request) -> auth.Client:
    forwarded = request.headers.get("x-forwarded-for")
    return auth.Client(
        address=request.client.host if request.client else None,
        forwarded_for=forwarded[:200] if forwarded else None,
    )


def _set_cookie(request: Request, response: Response, token: str, lasts: timedelta) -> None:
    response.set_cookie(
        auth.COOKIE_NAME,
        token,
        max_age=int(lasts.total_seconds()),
        path="/",
        secure=request.app.state.auth_cookie_secure,
        httponly=True,
        samesite="strict",
    )


def _clear_cookie(request: Request, response: Response) -> None:
    response.delete_cookie(
        auth.COOKIE_NAME,
        path="/",
        secure=request.app.state.auth_cookie_secure,
        httponly=True,
        samesite="strict",
    )


def _live_session(request: Request, response: Response, db: Session) -> bool:
    """Whether the request carries a live session, renewing the cookie when it was extended."""
    token = request.cookies.get(auth.COOKIE_NAME)
    now = _now(request)
    seen = auth.touch_session(db, token, now)
    if seen is None:
        return False
    if seen.extended and token:
        _set_cookie(request, response, token, seen.expires_at - now)
    return True


def require_session(request: Request, response: Response) -> None:
    """Every protected route's gate. With no password set it refuses with what to run, never
    opening up. Its own database session, so a route's session starts with no transaction.
    """
    with _db(request) as db:
        if not auth.password_is_set(db):
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, auth.NO_PASSWORD)
        if not _live_session(request, response, db):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, _LOG_IN)


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=auth.MAX_PASSWORD_LENGTH)


class AuthStateOut(BaseModel):
    password_set: bool = Field(description="False until `alphapulse auth set-password` is run.")
    authenticated: bool = Field(description="Whether this request carries a live session.")


def _minutes(left: timedelta) -> str:
    minutes = max(math.ceil(left.total_seconds() / 60), 1)
    return f"{minutes} minute" if minutes == 1 else f"{minutes} minutes"


# Room for the longest password with every character sent as a 12-byte JSON escape.
_login_body = raw_body(
    "application/json", 12 * auth.MAX_PASSWORD_LENGTH + 64, what="the request body"
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/state")
def auth_state(request: Request, response: Response) -> AuthStateOut:
    with _db(request) as db:
        password_set = auth.password_is_set(db)
        authenticated = password_set and _live_session(request, response, db)
    return AuthStateOut(password_set=password_set, authenticated=authenticated)


@router.post(
    "/login",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=problems(401, 413, 415, 422, 429, 503),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": LoginIn.model_json_schema()}},
        }
    },
)
def log_in(request: Request, body: Annotated[bytes, Depends(_login_body)]) -> Response:
    """Starts a 30-day session in an HttpOnly cookie. After 5 failures within 15 minutes every
    login is refused for 15 minutes, the right password included. No refusal repeats what was
    sent.
    """
    try:
        password = LoginIn.model_validate_json(body).password
    except ValidationError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _BAD_LOGIN) from None
    now = _now(request)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    with _db(request) as db:
        try:
            token = auth.log_in(
                db, password, _client(request), now, replacing=request.cookies.get(auth.COOKIE_NAME)
            )
        except auth.NoPasswordError:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, auth.NO_PASSWORD) from None
        except auth.WrongPasswordError:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong password.") from None
        except auth.LockedOutError as locked:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                f"Too many failed logins. Try again in {_minutes(locked.remaining)}.",
                headers={"Retry-After": str(math.ceil(locked.remaining.total_seconds()))},
            ) from None
    _set_cookie(request, response, token, auth.SESSION_LIFETIME)
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def log_out(request: Request) -> Response:
    """Ends this browser's session, if it has one, and clears the cookie either way."""
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    with _db(request) as db:
        auth.log_out(db, request.cookies.get(auth.COOKIE_NAME), _client(request))
    _clear_cookie(request, response)
    return response


@router.post(
    "/logout-everywhere",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_session)],
    responses=problems(401, 503),
)
def log_out_everywhere(request: Request) -> Response:
    """Ends every session on every device, this one included."""
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    with _db(request) as db:
        auth.log_out_everywhere(db, _client(request))
    _clear_cookie(request, response)
    return response

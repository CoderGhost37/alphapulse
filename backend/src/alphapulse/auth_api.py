"""The login routes, and the dependencies the app runs every route under: a session for
everything in /api but the four routes here that must work logged out, a custom header on
every unsafe method so another site cannot make the browser send one, and the portfolio unlock
for the routes that return Kushagra's book.
"""

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from alphapulse import auth
from alphapulse.http_body import problems, raw_body
from alphapulse.system_api import IstDatetime

# A browser sends a custom header cross-origin only after a CORS preflight, which this API
# never grants, so a form or script on another site cannot send it.
CSRF_HEADER = "X-AlphaPulse-CSRF"
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_LOG_IN = "Log in to continue."
_BAD_LOGIN = 'Send JSON of the form {"password": "..."}.'
PORTFOLIO_LOCKED = "Unlock the portfolio to see this."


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


def _set_cookie(
    request: Request, response: Response, name: str, token: str, lasts: timedelta
) -> None:
    response.set_cookie(
        name,
        token,
        max_age=int(lasts.total_seconds()),
        path="/",
        secure=request.app.state.auth_cookie_secure,
        httponly=True,
        samesite="strict",
    )


def _clear_cookies(request: Request, response: Response, *names: str) -> None:
    for name in names:
        response.delete_cookie(
            name,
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
        _set_cookie(request, response, auth.COOKIE_NAME, token, seen.expires_at - now)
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


def _portfolio_access(request: Request, db: Session) -> auth.PortfolioAccess:
    return auth.portfolio_access(
        db,
        request.cookies.get(auth.COOKIE_NAME),
        request.cookies.get(auth.PORTFOLIO_COOKIE_NAME),
        _now(request),
    )


def book_visible(request: Request) -> bool:
    """Whether this request may be shown Kushagra's book: no portfolio lock is set, or this
    browser has unlocked it. A route anyone logged in may read takes this to leave out what
    only his holdings put there.
    """
    with _db(request) as db:
        return _portfolio_access(request, db).book_visible


BookVisible = Annotated[bool, Depends(book_visible)]


@dataclass(frozen=True)
class Access:
    logged_in: bool
    book_visible: bool


def access_now(request: Request) -> Access:
    """What the request's cookies open at this moment, for a response that outlives its gates.
    It extends nothing, so an open stream does not keep a session alive.
    """
    with _db(request) as db:
        return Access(
            logged_in=auth.session_is_live(
                db, request.cookies.get(auth.COOKIE_NAME), _now(request)
            ),
            book_visible=_portfolio_access(request, db).book_visible,
        )


def require_portfolio_unlock(visible: BookVisible) -> None:
    """The second gate, on every route that returns his book. 423 tells the browser apart from
    a logged-out 401 and from the CSRF refusal's 403.
    """
    if not visible:
        raise HTTPException(status.HTTP_423_LOCKED, PORTFOLIO_LOCKED)


class PasswordIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=auth.MAX_PASSWORD_LENGTH)


class AuthStateOut(BaseModel):
    password_set: bool = Field(description="False until `alphapulse auth set-password` is run.")
    authenticated: bool = Field(description="Whether this request carries a live session.")
    portfolio_lock_set: bool = Field(
        description="False until `alphapulse auth set-portfolio-lock` is run. Until then a "
        "login shows the portfolio too."
    )
    portfolio_unlocked: bool = Field(
        description="Whether this browser has the portfolio unlocked now."
    )
    unlocked_until: IstDatetime | None = Field(
        description="When that unlock ends. Using the portfolio does not extend it."
    )


def _minutes(left: timedelta) -> str:
    minutes = max(math.ceil(left.total_seconds() / 60), 1)
    return f"{minutes} minute" if minutes == 1 else f"{minutes} minutes"


def _sent_password(body: bytes) -> str:
    """Validated by hand, so that no refusal repeats what was sent."""
    try:
        return PasswordIn.model_validate_json(body).password
    except ValidationError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _BAD_LOGIN) from None


def _too_many(locked: auth.LockedOutError, tries: str) -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        f"Too many failed {tries}. Try again in {_minutes(locked.remaining)}.",
        headers={"Retry-After": str(math.ceil(locked.remaining.total_seconds()))},
    )


_PASSWORD_BODY = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": PasswordIn.model_json_schema()}},
    }
}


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
        access = _portfolio_access(request, db)
    until = access.unlocked_until if authenticated else None
    return AuthStateOut(
        password_set=password_set,
        authenticated=authenticated,
        portfolio_lock_set=access.lock_set,
        portfolio_unlocked=until is not None,
        unlocked_until=until,
    )


@router.post(
    "/login",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=problems(401, 413, 415, 422, 429, 503),
    openapi_extra=_PASSWORD_BODY,
)
def log_in(request: Request, body: Annotated[bytes, Depends(_login_body)]) -> Response:
    """Starts a 30-day session in an HttpOnly cookie. An address with 5 failures within 15
    minutes is refused, the right password included, until the oldest of them is 15 minutes
    old; other addresses are not. No refusal repeats what was sent.
    """
    password = _sent_password(body)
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
            raise _too_many(locked, "logins") from None
    _set_cookie(request, response, auth.COOKIE_NAME, token, auth.SESSION_LIFETIME)
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def log_out(request: Request) -> Response:
    """Ends this browser's session, if it has one, and with it the portfolio unlock made
    under it. Clears both cookies either way.
    """
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    with _db(request) as db:
        auth.log_out(db, request.cookies.get(auth.COOKIE_NAME), _client(request))
    _clear_cookies(request, response, auth.COOKIE_NAME, auth.PORTFOLIO_COOKIE_NAME)
    return response


@router.post(
    "/logout-everywhere",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_session)],
    responses=problems(401, 503),
)
def log_out_everywhere(request: Request) -> Response:
    """Ends every session on every device, this one included, and every portfolio unlock."""
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    with _db(request) as db:
        auth.log_out_everywhere(db, _client(request))
    _clear_cookies(request, response, auth.COOKIE_NAME, auth.PORTFOLIO_COOKIE_NAME)
    return response


@router.post(
    "/portfolio/unlock",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_session)],
    responses=problems(401, 403, 409, 413, 415, 422, 429, 503),
    openapi_extra=_PASSWORD_BODY,
)
def unlock_portfolio(request: Request, body: Annotated[bytes, Depends(_login_body)]) -> Response:
    """Opens the portfolio routes to this browser for 12 hours, in an HttpOnly cookie of its
    own that ends with the session. An address with 5 failures within 15 minutes is refused,
    the right password included, until the oldest of them is 15 minutes old; other addresses
    are not. No refusal repeats what was sent.
    """
    password = _sent_password(body)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    with _db(request) as db:
        try:
            token = auth.unlock_portfolio(
                db, password, request.cookies.get(auth.COOKIE_NAME), _client(request), _now(request)
            )
        except auth.NoPortfolioLockError:
            raise HTTPException(status.HTTP_409_CONFLICT, auth.NO_PORTFOLIO_LOCK) from None
        except auth.NoSessionError:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, _LOG_IN) from None
        except auth.WrongPasswordError:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Wrong portfolio password.") from None
        except auth.LockedOutError as locked:
            raise _too_many(locked, "unlocks") from None
    _set_cookie(request, response, auth.PORTFOLIO_COOKIE_NAME, token, auth.UNLOCK_LIFETIME)
    return response


@router.post(
    "/portfolio/lock",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_session)],
    responses=problems(401, 503),
)
def lock_portfolio(request: Request) -> Response:
    """Ends this browser's portfolio unlock, if it has one, and clears its cookie either way."""
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    with _db(request) as db:
        auth.lock_portfolio(db, request.cookies.get(auth.PORTFOLIO_COOKIE_NAME), _client(request))
    _clear_cookies(request, response, auth.PORTFOLIO_COOKIE_NAME)
    return response

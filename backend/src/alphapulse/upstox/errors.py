class UpstoxError(Exception):
    pass


class ForbiddenRequestError(UpstoxError):
    pass


class UpstoxLoginMissingError(UpstoxError):
    pass


class UpstoxLoginUnreadableError(UpstoxLoginMissingError):
    """The login file is there but does not hold a JWT with a readable expiry."""


class UpstoxLoginExpiredError(UpstoxError):
    pass


class UpstoxLoginRejectedError(UpstoxError):
    pass


class StaticIpRequiredError(UpstoxError):
    pass


class UpstoxRateLimitedError(UpstoxError):
    pass


class UpstoxRefusedError(UpstoxError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"Upstox refused the request: {code} {message}".strip())
        self.code = code


class UpstoxUnavailableError(UpstoxError):
    pass


class UpstoxUnansweredError(UpstoxUnavailableError):
    """No whole answer came, as in a timeout, so Upstox may have refused the request with a 429."""


class UpstoxResponseError(UpstoxError):
    pass

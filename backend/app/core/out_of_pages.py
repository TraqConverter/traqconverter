from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

CODE = "insufficient_credits"


def _pages(n: int) -> str:
    return f"{n} page{'' if n == 1 else 's'}"


class OutOfPagesError(HTTPException):
    """A 402 that tells the upload page how short the account is, so it can offer a pack or a plan."""

    def __init__(self, needed: int, available: int):
        left = "none" if available <= 0 else _pages(available)
        super().__init__(status_code=402, detail=f"This document has {_pages(needed)} and you have {left} left.")
        self.needed = needed
        self.available = max(0, available)


async def out_of_pages_handler(request: Request, exc: OutOfPagesError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": exc.detail,
            "code": CODE,
            "pages_needed": exc.needed,
            "pages_available": exc.available,
        },
    )

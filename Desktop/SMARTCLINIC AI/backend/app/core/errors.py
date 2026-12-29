from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse


class APIError(HTTPException):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(status_code=status_code, detail={"code": code, "message": message})


async def api_error_handler(_request: Request, error: HTTPException) -> JSONResponse:
    if isinstance(error.detail, dict):
        body = error.detail
    else:
        body = {"code": "HTTP_ERROR", "message": str(error.detail)}
    return JSONResponse(
        status_code=error.status_code,
        content={"error": body},
        headers=error.headers,
    )

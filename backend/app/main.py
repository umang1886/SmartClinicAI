from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi import HTTPException
from pydantic import BaseModel

from app.api.auth import router as auth_router
from app.api.billing import router as billing_router
from app.api.communications import router as communications_router
from app.api.doctor import router as doctor_router
from app.api.laboratory import router as laboratory_router
from app.api.patient import router as patient_router
from app.api.pharmacy import router as pharmacy_router
from app.api.reception import router as reception_router
from app.api.reception_workflow import router as reception_workflow_router
from app.api.verification import router as verification_router
from app.core.config import get_settings
from app.core.errors import api_error_handler

settings = get_settings()

app = FastAPI(title="SmartClinic API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.frontend_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "apikey"],
)
app.add_exception_handler(HTTPException, api_error_handler)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(billing_router, prefix="/api/v1")
app.include_router(communications_router, prefix="/api/v1")
app.include_router(doctor_router, prefix="/api/v1")
app.include_router(laboratory_router, prefix="/api/v1")
app.include_router(patient_router, prefix="/api/v1")
app.include_router(pharmacy_router, prefix="/api/v1")
app.include_router(reception_router, prefix="/api/v1")
app.include_router(reception_workflow_router, prefix="/api/v1")
app.include_router(verification_router, prefix="/api/v1")


class HealthResponse(BaseModel):
    status: str
    service: str


@app.get("/health", response_model=HealthResponse, tags=["health"])
def health_check() -> HealthResponse:
    return HealthResponse(status="ok", service="smartclinic-api")

"""Porter's HTTP API. Routes stay thin; the work happens in service.py."""

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from backend import service
from backend.mock_data import SCENARIOS
from backend.schemas import (
    AccessRequest,
    OutcomeInput,
    RequestResult,
    RequestSummary,
    Scenario,
)

app = FastAPI(title="Porter", description="AI Model Access Governance Agent (prototype)")


@app.exception_handler(service.InvalidRequest)
def invalid_request(_: Request, error: service.InvalidRequest) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(error)})


@app.exception_handler(service.NotFound)
def not_found(_: Request, error: service.NotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(error)})


@app.exception_handler(service.Conflict)
def conflict(_: Request, error: service.Conflict) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(error)})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/scenarios")
def scenarios() -> list[Scenario]:
    return list(SCENARIOS.values())


@app.post("/requests", status_code=201)
def create_request(request: AccessRequest, response: Response) -> RequestResult:
    """201 for a new request, 200 when an active one already exists."""
    result = service.submit_request(request)
    if result.duplicate:
        response.status_code = 200
    return result


@app.get("/requests")
def list_requests() -> list[RequestSummary]:
    return service.list_requests()


@app.get("/requests/{request_id}")
def get_request(request_id: str) -> RequestResult:
    return service.get_request(request_id)


@app.post("/requests/{request_id}/outcome")
def record_outcome(request_id: str, outcome: OutcomeInput) -> RequestResult:
    return service.record_outcome(request_id, outcome)


@app.post("/entitlements/{entitlement_id}/revoke")
def revoke_entitlement(entitlement_id: str) -> RequestResult:
    return service.revoke_entitlement(entitlement_id)

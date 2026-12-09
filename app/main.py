"""Punto de entrada de la aplicación ASGI."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.database.connection import DatabaseUnavailableError
from app.errors import ApplicationError
from app.platform43 import access as access43, auth as auth43, commercial_routes, modalities, operations, voice
from app.platform43.origins import browser_origins
from app.evaluation import router as evaluation_router
from app.routes.continuous import router as continuous_router
from app.routes.health import router as health_router
from app.routes.vehiculos import router as vehicles_router
from app.routes.demos import router as demos_router
from app.routes.websocket import router as websocket_router
from app.runtime import runtime


@asynccontextmanager
async def lifespan(application):
    runtime.bind_loop()
    application.state.runtime = runtime
    try:
        yield
    finally:
        await runtime.shutdown()

app = FastAPI(
    title="API Vehículo IoT",
    description=(
        "Control, Monitoreo y Administración IoT con 21 SP históricos. "
        "Con IOT43_ENABLED se usan sesiones por rol y autorización por unidad. "
        "El monitor se abre con un ticket de un solo uso. "
        "Con 4.3 deshabilitada, las rutas históricas mantienen sus métodos y permisos. "
        "El canal de actuación usa una credencial de dispositivo independiente."
    ),
    version="0.4.3",
    lifespan=lifespan,
)

app.middleware("http")(access43.gate_legacy)
class PlatformCors:
    def __init__(self, app, **options):
        self.legacy = CORSMiddleware(app, **options, allow_methods=["GET", "POST", "OPTIONS"])
        self.platform = CORSMiddleware(app, **options,
                                      allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])

    async def __call__(self, scope, receive, send):
        service = self.platform if scope.get("path", "").startswith("/plataforma/") else self.legacy
        await service(scope, receive, send)


app.add_middleware(
    PlatformCors,
    allow_origins=browser_origins(),
    allow_credentials=False,
    allow_headers=["X-API-Key", "Content-Type", "Accept", "Authorization", "X-IoT-Barrier", access43.SOURCE_HEADER],
)

app.include_router(health_router)
app.include_router(vehicles_router)
app.include_router(demos_router)
app.include_router(websocket_router)
app.include_router(evaluation_router)
app.include_router(continuous_router)
app.include_router(auth43.router)
app.include_router(access43.router)
app.include_router(commercial_routes.router)
app.include_router(operations.router)
app.include_router(modalities.router)
app.include_router(voice.router)


@app.exception_handler(ApplicationError)
async def application_error_handler(request, error: ApplicationError) -> JSONResponse:
    return JSONResponse(status_code=error.status_code, content={"detail": error.message})


@app.exception_handler(DatabaseUnavailableError)
async def database_error_handler(request, error: DatabaseUnavailableError) -> JSONResponse:
    if error.code == "conflict":
        code, message = 409, "La operación entra en conflicto con datos duplicados o relacionados."
    elif error.code == "validation":
        code, message = 422, "Los datos no son válidos para esta operación."
    elif error.code in {"query", "permission"}:
        code, message = 500, "No se pudo completar la operación."
    else:
        code, message = 503, "Base de datos no disponible."
    return JSONResponse(status_code=code, content={"detail": message})


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request, error: RequestValidationError) -> JSONResponse:
    # Pydantic incluye el valor recibido en sus errores por defecto. No lo reflejamos.
    details = [{"loc": e["loc"], "type": e["type"], "msg": "Valor inválido."}
               for e in error.errors()]
    return JSONResponse(status_code=422, content={"detail": details})


@app.exception_handler(Exception)
async def unexpected_error_handler(request, error: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": "Error interno de la API."})

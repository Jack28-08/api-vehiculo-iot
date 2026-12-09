"""A proposal is bound to the buyer, source, vehicle and current STOP barrier."""

import asyncio
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from app.errors import ApplicationError
from app.models.vehiculos import MovimientoEjecutar
from app.platform43 import access, auth, voice_provider
from app.platform43.modalities import require_modes
from app.platform43.voice_intent import INTENTS, TextInput, VoicePreview, analyze
from app.routes.vehiculos import IdRuta, Service
from app.runtime import runtime


router = APIRouter(prefix="/plataforma/modos/voz", tags=["NODE/01 VOICE"])
PROPOSAL_SECONDS = 15
audio_quota = auth.LoginQuota()


@dataclass(frozen=True)
class Proposal:
    vehicle: int
    source: str
    barrier: UUID
    intent: str
    duration: int
    expires: float


class Proposals:
    def __init__(self, clock=monotonic):
        self.clock = clock
        self.lock = Lock()
        self.pending = {}

    def issue(self, scope, token, barrier, preview):
        with self.lock:
            now = self.clock()
            self.pending = {actor: item for actor, item in self.pending.items() if item[1].expires > now}
            if len(self.pending) >= 128 and scope.session_id not in self.pending:
                raise ApplicationError(429, "Espera para solicitar otra propuesta.", "voice_rate")
            key = uuid4()
            self.pending[scope.session_id] = (key, Proposal(scope.vehicle_id, token, barrier, preview.intencion,
                                                           preview.duracion_ms, now + PROPOSAL_SECONDS))
            return key

    def consume(self, scope, key, token, barrier):
        with self.lock:
            item = self.pending.get(scope.session_id)
            if not item or item[0] != key:
                raise ApplicationError(409, "La propuesta ya fue reemplazada o usada.", "voice_stale")
            self.pending.pop(scope.session_id)
            proposal = item[1]
            if (proposal.expires <= self.clock() or proposal.vehicle != scope.vehicle_id
                    or proposal.source != token or proposal.barrier != barrier):
                raise ApplicationError(409, "La propuesta perdió vigencia. Interpreta la orden de nuevo.", "voice_stale")
            return proposal


proposals = Proposals()


def _scope_for_voice(actor, vehicle_id, request):
    require_modes()
    if actor.rol != "comprador":
        raise ApplicationError(403, "La voz requiere una sesión de comprador.", "voice_scope")
    scope = access._with_unit(actor, vehicle_id)
    if not scope.fisico:
        raise ApplicationError(403, "Esta propuesta física requiere la unidad asignada.", "voice_scope")
    _, barrier = access.physical_source(scope, request, ("voice",))
    return scope, request.headers[access.SOURCE_HEADER], barrier


def _command(scope, intention):
    code = INTENTS[intention][0]
    if not code:
        return None
    with auth.manager.transaction() as db:
        access._verify_locked(db, scope, code, None)
        command = auth.one(db, """SELECT id_comando,nombre,codigo FROM comandos
            WHERE id_vehiculo=%s AND codigo=%s AND activo=1""", (scope.vehicle_id, code))
    if command is None:
        raise ApplicationError(422, "La intención no está en el catálogo de la unidad.", "voice_command")
    runtime.continuous.validate_pulse_code(command["codigo"], command["nombre"])
    return command["id_comando"]


@router.get("/estado")
def status(response: Response):
    require_modes()
    response.headers["Cache-Control"] = "no-store"
    return {"proveedores_configurados": voice_provider.configuration()}


@router.post("/texto", response_model=VoicePreview)
def text_preview(payload: TextInput, response: Response):
    require_modes()
    response.headers["Cache-Control"] = "no-store"
    return analyze(payload.texto)


@router.post("/audio", response_model=VoicePreview)
async def audio_preview(request: Request, response: Response, actor: auth.ActorDep,
                        proveedor: Literal["groq", "gemini"] = "groq"):
    require_modes()
    if actor.rol != "comprador":
        raise ApplicationError(403, "La transcripción requiere una sesión de comprador.", "voice_scope")
    if proveedor not in voice_provider.configuration():
        raise ApplicationError(503, "El proveedor seleccionado no está configurado.", "voice_unconfigured")
    mime = request.headers.get("content-type", "").split(";", 1)[0].lower()
    if mime not in voice_provider.MIME_EXT:
        raise ApplicationError(415, "Formato de audio no admitido.", "voice_media")
    client = request.client.host if request.client else ""
    audio_quota.acquire(client, f"voz-{actor.id}")
    audio = bytearray()
    async for chunk in request.stream():
        if len(audio) + len(chunk) > voice_provider.MAX_AUDIO:
            raise ApplicationError(413, "La grabación supera 2 MiB.", "voice_media")
        audio.extend(chunk)
    if not audio:
        raise ApplicationError(422, "La grabación está vacía.", "voice_media")
    response.headers["Cache-Control"] = "no-store"
    return await run_in_threadpool(voice_provider.interpret_audio, proveedor, bytes(audio), mime)


@router.post("/{id_vehiculo}/propuestas", status_code=201)
def preview(id_vehiculo: IdRuta, payload: TextInput, actor: auth.ActorDep, request: Request, response: Response):
    scope, token, barrier = _scope_for_voice(actor, id_vehiculo, request)
    interpretation = analyze(payload.texto)
    if not interpretation.valido:
        raise ApplicationError(422, "Describe un solo movimiento compatible.", "voice_invalid")
    _command(scope, interpretation.intencion)
    key = proposals.issue(scope, token, barrier, interpretation)
    response.headers["Cache-Control"] = "no-store"
    return {**interpretation.model_dump(), "propuesta": key, "vigencia_s": PROPOSAL_SECONDS}


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    propuesta: UUID
    confirmado: Literal[True]


def _confirm(id_vehiculo, payload, actor, request, service):
    scope, token, barrier = _scope_for_voice(actor, id_vehiculo, request)
    proposal = proposals.consume(scope, payload.propuesta, token, barrier)
    command_id = _command(scope, proposal.intent)
    if command_id is None:
        return None
    policy = access.command_policy(scope, command_id)
    result = service.ejecutar_movimiento(
        id_vehiculo, MovimientoEjecutar(id_comando=command_id, origen="NODE01-VOICE", id_solicitud=payload.propuesta),
        control_barrier=str(barrier), platform_policy=policy, duration_ms=proposal.duration,
    )
    return {"aceptado": True, "id_operacion": result.id_operacion, "duracion_ms": proposal.duration}


@router.post("/{id_vehiculo}/confirmar")
async def confirm(id_vehiculo: IdRuta, payload: Confirmation, actor: auth.ActorDep, request: Request,
                  response: Response, service: Service):
    work = runtime.track_control(asyncio.create_task(run_in_threadpool(_confirm, id_vehiculo, payload, actor, request, service)))
    result = await asyncio.shield(work)
    if result is None:
        stop = runtime.track_control(asyncio.create_task(runtime.demos.stop(id_vehiculo)))
        result = await asyncio.shield(stop)
    response.headers["Cache-Control"] = "no-store"
    return result

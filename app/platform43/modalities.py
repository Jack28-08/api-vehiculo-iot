"""Control lease for the selected input and owner-authorized physical exhibition."""

from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, StrictBool

from app.errors import ApplicationError
from app.platform43 import access, auth, commercial
from app.routes.vehiculos import IdRuta
from app.runtime import runtime
from app.services.continuous import VEHICLE_ID


router = APIRouter(prefix="/plataforma/modos", tags=["Modalidades NODE/01"])


def require_modes():
    auth.require_enabled()
    if not runtime.continuous.modalities:
        raise ApplicationError(404, "Modalidades deshabilitadas.", "modalities_disabled")


class ArmInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    fuente: Literal["manual", "vision", "motion", "voice"]
    confirmado: Literal[True]


class ExhibitionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    habilitada: StrictBool


@router.get("")
def status(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"habilitados": auth.platform_enabled() and runtime.continuous.modalities}


@router.post("/{id_vehiculo}/fuente", status_code=201)
def arm(id_vehiculo: IdRuta, actor: auth.ActorDep, payload: ArmInput, response: Response):
    require_modes()
    scope = access._with_unit(actor, id_vehiculo)
    if not scope.fisico or id_vehiculo != VEHICLE_ID or (scope.guest and payload.fuente != "manual"):
        raise ApplicationError(403, "Esta modalidad no está autorizada para la unidad.", "source_scope")
    with auth.manager.transaction() as db:
        access._verify_locked(db, scope, None, None)
        auth.audit(db, actor.id, f"armado_{payload.fuente}", "unidad", scope.unit_id)
        grant = runtime.continuous.arm_source(scope.control_identity(), payload.fuente)
    runtime.demos.signal_cancel(id_vehiculo)
    response.headers["Cache-Control"] = "no-store"
    return grant


@router.post("/{id_vehiculo}/fuente/renovar")
def keep_source(id_vehiculo: IdRuta, actor: auth.ActorDep, request: Request, response: Response):
    require_modes()
    scope = access._with_unit(actor, id_vehiculo)
    if not scope.fisico or id_vehiculo != VEHICLE_ID:
        raise ApplicationError(403, "Unidad sin control físico.", "source_scope")
    response.headers["Cache-Control"] = "no-store"
    return runtime.continuous.require_source(scope.control_identity(), request.headers.get(access.SOURCE_HEADER),
                                             access.SOURCES, renew=True)


@router.delete("/{id_vehiculo}/fuente", status_code=204)
def disarm(id_vehiculo: IdRuta, actor: auth.ActorDep, request: Request):
    require_modes()
    scope = access._with_unit(actor, id_vehiculo)
    if scope.fisico and runtime.continuous.disarm_source(scope.control_identity(), request.headers.get(access.SOURCE_HEADER)):
        runtime.demos.signal_cancel(id_vehiculo)


@router.post("/exhibicion/{id_unidad}")
def exhibition(id_unidad: IdRuta, actor: auth.ActorDep, payload: ExhibitionInput, response: Response):
    require_modes()
    with auth.manager.transaction() as db:
        actor = auth.active_actor(db, session_id=actor.session_id, locking=True)
        unit = commercial.owner_unit(db, actor, id_unidad, lock=True)
        if unit["id_vehiculo"] != VEHICLE_ID or not unit["fisico"]:
            raise ApplicationError(403, "Unidad sin exhibición física.", "exhibition_scope")
        if payload.habilitada and not (unit["modelo_activo"] and unit["modelo_publicado"]):
            raise ApplicationError(409, "El modelo debe estar publicado y activo.", "exhibition_scope")
        seconds = commercial.commercial_settings().guest_seconds if payload.habilitada else 0
        if seconds:
            commercial.end_reservations(db, id_unidad)
        else:
            commercial._fence(db, unit)
        auth.audit(db, actor.id, "abrir_exhibicion" if seconds else "cerrar_exhibicion", "unidad", id_unidad)
        runtime.continuous.set_exhibition(id_unidad, unit["version"], seconds)
    runtime.demos.signal_cancel(VEHICLE_ID)
    response.headers["Cache-Control"] = "no-store"
    return {"habilitada": payload.habilitada, "duracion_s": seconds}

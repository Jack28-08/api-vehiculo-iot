"""Independent validation of one Spanish command and its server-side duration."""

from decimal import Decimal
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.services.continuous import LEGACY_DURATIONS_MS


INTENTS = {
    "detener": (0, r"(?:deten(?:er|te)?|alto|para|parar|frena|frenar|stop)"),
    "avanzar": (2, r"(?:avanza(?:r)?|hacia adelante|adelante)"),
    "retroceder": (5, r"(?:retrocede(?:r)?|reversa|hacia atras|atras)"),
    "izquierda": (1, r"(?:gira(?:r)? )?(?:a la |hacia la )?izquierda"),
    "derecha": (8, r"(?:gira(?:r)? )?(?:a la |hacia la )?derecha"),
    "avance_izquierda": (9, r"(?:avanza(?:r)?|adelante)(?: en diagonal)? (?:a la |hacia la )?izquierda"),
    "avance_derecha": (10, r"(?:avanza(?:r)?|adelante)(?: en diagonal)? (?:a la |hacia la )?derecha"),
    "reversa_izquierda": (11, r"(?:retrocede(?:r)?|reversa|atras)(?: en diagonal)? (?:a la |hacia la )?izquierda"),
    "reversa_derecha": (12, r"(?:retrocede(?:r)?|reversa|atras)(?: en diagonal)? (?:a la |hacia la )?derecha"),
    "subir_grua": (4, r"(?:sube|subir|eleva|elevar) (?:la )?grua"),
    "bajar_grua": (7, r"(?:baja|bajar|desciende|descender) (?:la )?grua"),
    "velocidad": (3, r"(?:cambia(?:r)?|ajusta(?:r)?) (?:la |de )?velocidad"),
}
_WORDS = {word: Decimal(value) for word, value in {
    "un": "1", "uno": "1", "una": "1", "medio": "0.5", "media": "0.5", "dos": "2",
    "tres": "3", "cuatro": "4", "cinco": "5", "seis": "6", "siete": "7",
    "ocho": "8", "nueve": "9", "diez": "10", "un segundo y medio": "1.5",
}.items()}
_DURATION = re.compile(r"(?: por| durante)? (?P<value>\d{1,4}(?:[.,]\d{1,3})?|"
                       + "|".join(re.escape(word) for word in _WORDS if word != "un segundo y medio")
                       + r") (?P<unit>milisegundos?|ms|segundos?)\Z")


class TextInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    texto: str = Field(strict=True, min_length=1, max_length=240)


class VoicePreview(BaseModel):
    valido: bool
    transcripcion: str
    intencion: str | None = None
    duracion_ms: int | None = None
    solicitada_ms: int | None = None
    motivo: str | None = None


def analyze(transcript):
    original = transcript.strip()[:240]
    phrase = "".join(c for c in unicodedata.normalize("NFD", original.lower()) if not unicodedata.combining(c))
    phrase = " ".join(phrase.strip(" .!?¿¡").split())
    phrase = re.sub(r"^(?:por favor[ ,]+|(?:puedes|podrias|quiero que) )", "", phrase)
    phrase = re.sub(r"[,]? por favor$", "", phrase)
    requested = None
    duration = _DURATION.search(phrase)
    if phrase.endswith(" un segundo y medio"):
        requested = 1500
        phrase = re.sub(r"(?: por| durante)? un segundo y medio$", "", phrase)
    elif duration:
        value = duration["value"]
        amount = _WORDS[value] if value in _WORDS else Decimal(value.replace(",", "."))
        requested = int(amount * (1000 if duration["unit"].startswith("segundo") else 1))
        phrase = phrase[:duration.start()]
    for intention, (code, pattern) in INTENTS.items():
        if re.fullmatch(pattern, phrase):
            maximum = LEGACY_DURATIONS_MS.get(code, 900) if code else 0
            if requested is not None and (requested < 50 or not code or code == 3):
                break
            return VoicePreview(valido=True, transcripcion=original, intencion=intention,
                                duracion_ms=maximum if requested is None else min(requested, maximum, 1000),
                                solicitada_ms=requested)
    return VoicePreview(valido=False, transcripcion=original,
                        motivo="Usa una sola acción del catálogo con una duración clara.")


_Names = Literal["detener", "avanzar", "retroceder", "izquierda", "derecha", "avance_izquierda",
                 "avance_derecha", "reversa_izquierda", "reversa_derecha", "subir_grua",
                 "bajar_grua", "velocidad", "rechazar"]


class ProviderIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    intencion: _Names
    solicitada_ms: int | None


class AudioIntent(ProviderIntent):
    transcripcion: str

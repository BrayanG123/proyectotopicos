"""
Agente de reseñas.

Patron 7 - Router y especialistas: una primera llamada a Gemini decide la
ruta (analizar una reseña, consultar el modelo, pedir informacion o
rechazar por fuera de alcance).

Patron 4 - Prompt chaining: la salida del router (la reseña extraida)
alimenta la herramienta del primer parcial y su resultado real alimenta
una segunda llamada que redacta la respuesta final.

Cada ejecucion queda registrada en logs/agent_runs.jsonl.
"""
import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Literal

import httpx2  # el SDK de Gemini lanza estos errores de red
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from app.core.config import PROJECT_ROOT
from app.services import model_service, report_service

logger = logging.getLogger(__name__)

# .env (ignorado por git) en la raiz: GEMINI_API_KEY y, opcional, AGENT_MODEL.
load_dotenv(PROJECT_ROOT / ".env")
MODEL = os.getenv("AGENT_MODEL", "gemini-3.5-flash-lite")
MAX_TOOL_CALLS = 2
LOG_PATH = PROJECT_ROOT / "logs" / "agent_runs.jsonl"

Ruta = Literal["analizar_resena", "consultar_modelo",
               "pedir_info", "fuera_de_alcance"]

FUERA_DE_ALCANCE = ("Solo puedo analizar reseñas de productos o responder "
                    "preguntas sobre el modelo que las puntua.")
FALLO_PREDICCION = ("El servicio de prediccion no esta disponible en este "
                    "momento, asi que no puedo puntuar la reseña. "
                    "Intenta de nuevo mas tarde.")
FALLO_METRICAS = ("Aun no hay metricas del modelo. Hay que ejecutar el "
                  "entrenamiento antes de consultarlas.")
PEDIR_RESENA = "¿Cual es el texto de la reseña que quieres analizar?"


class Decision(BaseModel):
    """Salida estructurada del router."""
    ruta: Ruta
    motivo: str
    resena: str | None
    pregunta: str | None


class LLMNoDisponible(Exception):
    """Gemini no respondio: credenciales, red o servicio."""


ROUTER_SYSTEM = """Eres el router de un asistente de reseñas de productos en español.
El sistema tiene un modelo de ML que predice de 1 a 5 estrellas una reseña.
Elige UNA ruta para el mensaje del usuario:
- analizar_resena: el mensaje trae el texto de una reseña de producto para puntuarla, \
analizarla o responderla. Copia en "resena" el texto de la reseña tal cual, sin la instruccion.
- consultar_modelo: pregunta sobre el modelo, su precision, metricas o como funciona.
- pedir_info: quiere analizar una reseña pero no incluye su texto, o el mensaje es \
demasiado ambiguo. Escribe en "pregunta" lo que le falta al usuario.
- fuera_de_alcance: cualquier otra cosa (temas generales, codigo, tareas ajenas).
Explica tu eleccion en "motivo" en una frase. Deja en null los campos que no apliquen."""

ANALISTA_SYSTEM = """Eres un analista de atencion al cliente. Recibes una reseña y la \
puntuacion que le asigno el modelo de ML del sistema. Responde en español, en este formato:
Puntuacion del modelo: N/5 (confianza X %).
Diagnostico: 2 o 3 frases sobre lo que valora o critica el cliente.
Respuesta sugerida al cliente: un mensaje breve y cordial.
Texto plano, sin markdown. Usa la puntuacion del modelo tal como viene; si la confianza es menor a 50 %, dilo."""

METRICAS_SYSTEM = """Respondes preguntas sobre un modelo que predice de 1 a 5 estrellas \
reseñas en español. Usa solo las metricas JSON que recibes; si algo no esta ahi, dilo. \
Responde en español, en pocas frases y en texto plano, citando los valores."""

_client: genai.Client | None = None


def _cliente() -> genai.Client:
    global _client
    if _client is None:
        try:  # lee GEMINI_API_KEY del entorno
            # Reintenta errores temporales de Gemini (429, 5xx como "high demand").
            _client = genai.Client(http_options=types.HttpOptions(
                timeout=60_000,
                retry_options=types.HttpRetryOptions(attempts=4, max_delay=8),
            ))
        except ValueError as e:
            raise LLMNoDisponible("Falta configurar GEMINI_API_KEY.") from e
    return _client


def _generar(system: str, contenido: str, **config) -> types.GenerateContentResponse:
    """Una llamada a Gemini; traduce sus errores a un unico error para la API."""
    try:
        return _cliente().models.generate_content(
            model=MODEL,
            contents=contenido,
            config=types.GenerateContentConfig(system_instruction=system, **config),
        )
    except errors.APIError as e:
        if e.code == 429:
            raise LLMNoDisponible("Limite de uso de Gemini alcanzado.") from e
        raise LLMNoDisponible(f"Gemini respondio con error {e.code}: {e.message}") from e
    except httpx2.TransportError as e:
        raise LLMNoDisponible("No hay conexion con Gemini.") from e


def decidir_ruta(mensaje: str) -> Decision:
    """Llamada 1: el router elige la ruta con salida estructurada."""
    response = _generar(ROUTER_SYSTEM, mensaje,
                        response_mime_type="application/json",
                        response_schema=Decision)
    # Si Gemini bloquea la respuesta, parsed queda vacio.
    if not isinstance(response.parsed, Decision):
        return Decision(ruta="fuera_de_alcance", motivo="El modelo no devolvio una decision",
                        resena=None, pregunta=None)
    return response.parsed


def redactar(system: str, contenido: str) -> str:
    """Llamada 2: redacta la respuesta con el resultado de la herramienta."""
    texto = (_generar(system, contenido).text or "").strip()
    return texto or "No pude redactar una respuesta."


def _resumir_metricas(metricas: dict) -> dict:
    """Quita las matrices de confusion: son largas y no ayudan a responder."""
    if isinstance(metricas, dict):
        return {k: _resumir_metricas(v) for k, v in metricas.items()
                if k != "confusion_matrix"}
    return metricas


# Herramientas permitidas: el servicio del primer parcial y sus metricas.
HERRAMIENTAS = {
    "predecir_puntuacion": lambda args: model_service.predict(args["texto"]),
    "consultar_metricas": lambda args: _resumir_metricas(report_service.read_metrics()),
}


class Ejecucion:
    """Lleva la traza de una ejecucion y acota las llamadas a herramientas."""

    def __init__(self, mensaje: str):
        self.id = uuid.uuid4().hex[:8]
        self.mensaje = mensaje
        self.traza: list[dict] = []
        self.llamadas = 0

    def registrar(self, paso: str, **datos):
        self.traza.append({"paso": paso, **datos})

    def herramienta(self, nombre: str, args: dict):
        if nombre not in HERRAMIENTAS:
            raise ValueError(f"Herramienta no permitida: {nombre}")
        if self.llamadas >= MAX_TOOL_CALLS:
            raise RuntimeError("Se alcanzo el limite de llamadas a herramientas")
        self.llamadas += 1
        try:
            resultado = HERRAMIENTAS[nombre](args)
        except Exception as e:
            self.registrar("herramienta", nombre=nombre, args=args,
                           error=f"{type(e).__name__}: {e}")
            raise
        self.registrar("herramienta", nombre=nombre, args=args, resultado=resultado)
        return resultado


def _guardar(registro: dict):
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    except OSError:
        logger.exception("No se pudo escribir el registro del agente")


def ejecutar(mensaje: str) -> dict:
    """Punto de entrada: recibe el mensaje validado y devuelve la respuesta."""
    run = Ejecucion(mensaje)
    inicio = time.perf_counter()
    salida = {"ruta": None, "respuesta": "", "prediccion": None}
    try:
        decision = decidir_ruta(mensaje)
        run.registrar("router", **decision.model_dump())
        salida.update(_especialista(run, decision))
        return {"id": run.id, **salida, "traza": run.traza}
    except LLMNoDisponible as e:
        run.registrar("error", detalle=str(e))
        raise
    finally:
        _guardar({
            "id": run.id,
            "fecha": datetime.now(timezone.utc).isoformat(),
            "modelo_llm": MODEL,
            "entrada": mensaje,
            **salida,
            "traza": run.traza,
            "duracion_ms": round((time.perf_counter() - inicio) * 1000),
        })


def _especialista(run: Ejecucion, decision: Decision) -> dict:
    ruta = decision.ruta
    resena = (decision.resena or "").strip()

    # Limite del harness: sin texto de reseña no se llama al modelo de ML.
    if ruta == "analizar_resena" and len(resena) < 3:
        ruta = "pedir_info"
        run.registrar("validacion", detalle="El router no extrajo una reseña valida")

    if ruta == "pedir_info":
        return {"ruta": ruta, "respuesta": decision.pregunta or PEDIR_RESENA}

    if ruta == "fuera_de_alcance":
        return {"ruta": ruta, "respuesta": FUERA_DE_ALCANCE}

    if ruta == "consultar_modelo":
        try:
            metricas = run.herramienta("consultar_metricas", {})
        except FileNotFoundError:
            return {"ruta": ruta, "respuesta": FALLO_METRICAS}
        contenido = (f"<metricas>{json.dumps(metricas, ensure_ascii=False)}</metricas>\n"
                     f"<pregunta>{run.mensaje}</pregunta>")
        respuesta = redactar(METRICAS_SYSTEM, contenido)
        run.registrar("redaccion", caracteres=len(respuesta))
        return {"ruta": ruta, "respuesta": respuesta}

    # analizar_resena
    try:
        prediccion = run.herramienta("predecir_puntuacion", {"texto": resena})
    except Exception:
        return {"ruta": ruta, "respuesta": FALLO_PREDICCION}
    contenido = (f"<resena>{resena}</resena>\n"
                 f"<prediccion>{json.dumps(prediccion)}</prediccion>\n"
                 f"<solicitud>{run.mensaje}</solicitud>")
    respuesta = redactar(ANALISTA_SYSTEM, contenido)
    run.registrar("redaccion", caracteres=len(respuesta))
    return {"ruta": ruta, "respuesta": respuesta, "prediccion": prediccion}

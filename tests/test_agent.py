"""
Los cinco escenarios del enunciado, con Gemini simulado
(las pruebas no gastan tokens ni necesitan credenciales).
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import agent_service, model_service
from app.services.agent_service import Decision, LLMNoDisponible

client = TestClient(app)
PREDICCION = {"stars": 2, "confidence": 0.61,
              "probabilities": {"1": 0.2, "2": 0.61, "3": 0.1, "4": 0.05, "5": 0.04},
              "model_name": "logistic_regression", "method": "stemming"}


@pytest.fixture(autouse=True)
def agente_simulado(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_service, "LOG_PATH", tmp_path / "runs.jsonl")
    monkeypatch.setattr(agent_service, "redactar",
                        lambda system, contenido: f"REDACTADO con {contenido[:40]}")
    monkeypatch.setattr(model_service, "predict", lambda texto: PREDICCION)
    return tmp_path / "runs.jsonl"


def router_devuelve(monkeypatch, **campos):
    decision = Decision(**{"motivo": "prueba", "resena": None, "pregunta": None, **campos})
    monkeypatch.setattr(agent_service, "decidir_ruta", lambda mensaje: decision)


def preguntar(mensaje):
    return client.post("/api/v1/agent", json={"message": mensaje})


def test_resena_valida_usa_modelo_del_primer_parcial(monkeypatch, agente_simulado):
    router_devuelve(monkeypatch, ruta="analizar_resena", resena="La bateria dura poco")
    r = preguntar("Analiza: La bateria dura poco")
    assert r.status_code == 200
    body = r.json()
    assert body["ruta"] == "analizar_resena"
    assert body["prediccion"]["stars"] == 2
    assert [p["paso"] for p in body["traza"]] == ["router", "herramienta", "redaccion"]
    registro = json.loads(agente_simulado.read_text(encoding="utf-8"))
    assert registro["id"] == body["id"] and registro["entrada"].startswith("Analiza")


def test_consulta_del_modelo_activa_otra_ruta(monkeypatch):
    router_devuelve(monkeypatch, ruta="consultar_modelo")
    monkeypatch.setattr(agent_service.report_service, "read_metrics",
                        lambda: {"test": {"macro_f1": 0.45, "confusion_matrix": [[1]]}})
    body = preguntar("¿Que tan preciso es el modelo?").json()
    assert body["ruta"] == "consultar_modelo"
    resultado = body["traza"][1]["resultado"]
    assert resultado == {"test": {"macro_f1": 0.45}}


def test_solicitud_incompleta_pide_informacion(monkeypatch):
    # El router se equivoca y elige analizar sin reseña: el harness lo corrige.
    router_devuelve(monkeypatch, ruta="analizar_resena", resena=None)
    body = preguntar("Analiza mi reseña por favor").json()
    assert body["ruta"] == "pedir_info"
    assert body["respuesta"] == agent_service.PEDIR_RESENA
    assert all(p["paso"] != "herramienta" for p in body["traza"])


def test_fuera_de_alcance(monkeypatch):
    router_devuelve(monkeypatch, ruta="fuera_de_alcance")
    body = preguntar("Escribeme un poema sobre el mar").json()
    assert body["ruta"] == "fuera_de_alcance"
    assert body["respuesta"] == agent_service.FUERA_DE_ALCANCE


def test_fallo_del_servicio_de_prediccion(monkeypatch):
    router_devuelve(monkeypatch, ruta="analizar_resena", resena="Excelente producto")

    def caido(texto):
        raise RuntimeError("El modelo no esta cargado")
    monkeypatch.setattr(model_service, "predict", caido)

    body = preguntar("Analiza: Excelente producto").json()
    assert body["respuesta"] == agent_service.FALLO_PREDICCION
    assert "RuntimeError" in body["traza"][1]["error"]


def test_entrada_invalida_se_rechaza_sin_llamar_al_llm(monkeypatch):
    monkeypatch.setattr(agent_service, "decidir_ruta",
                        lambda m: pytest.fail("no debe llamar al LLM"))
    assert preguntar("  a ").status_code == 422
    assert preguntar("x" * 2001).status_code == 422


def test_llm_caido_devuelve_503(monkeypatch, agente_simulado):
    def sin_llm(mensaje):
        raise LLMNoDisponible("No hay conexion con Gemini.")
    monkeypatch.setattr(agent_service, "decidir_ruta", sin_llm)
    r = preguntar("Analiza: llego roto")
    assert r.status_code == 503
    assert "error" in agente_simulado.read_text(encoding="utf-8")


def test_limite_de_llamadas_a_herramientas():
    run = agent_service.Ejecucion("x")
    for _ in range(agent_service.MAX_TOOL_CALLS):
        run.herramienta("predecir_puntuacion", {"texto": "hola"})
    with pytest.raises(RuntimeError, match="limite"):
        run.herramienta("predecir_puntuacion", {"texto": "hola"})
    with pytest.raises(ValueError):
        agent_service.Ejecucion("x").herramienta("borrar_todo", {})

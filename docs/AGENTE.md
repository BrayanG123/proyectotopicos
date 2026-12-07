# Agente de reseñas (proyecto final)

**Versión del proyecto base:** commit `25e6f08` (app del primer parcial).

## Caso de uso

- **Tarea:** analizar la reseña de un producto y proponer una respuesta al cliente, o responder preguntas sobre el modelo.
- **Entrada:** un mensaje en lenguaje natural de 3 a 2000 caracteres, por ejemplo: «Analiza esta reseña y sugiéreme una respuesta: la batería dura poco y llegó rayado».
- **Resultado verificable:** la puntuación real de 1 a 5 del clasificador del primer parcial (con su confianza), un diagnóstico y una respuesta sugerida. Todo queda en la traza y en `logs/agent_runs.jsonl`.

## Flujo

```mermaid
flowchart TD
    U[Mensaje del usuario] --> V{Validación 3-2000 caracteres}
    V -- inválido --> E422[422 sin llamar al LLM]
    V -- válido --> R[Llamada 1 a Gemini: router con salida estructurada]
    subgraph P7[Patrón 7 · Router y especialistas]
        R -- analizar_resena --> A[Especialista de reseñas]
        R -- consultar_modelo --> M[Especialista del modelo]
        R -- pedir_info --> PI[Pide el dato que falta]
        R -- fuera_de_alcance --> FA[Rechazo explicado]
    end
    subgraph P4[Patrón 4 · Prompt chaining]
        A -- reseña extraída por la llamada 1 --> T1[Herramienta predecir_puntuacion = /predict del primer parcial]
        T1 -- estrellas y probabilidades --> W1[Llamada 2: diagnóstico y respuesta al cliente]
        M --> T2[Herramienta consultar_metricas]
        T2 -- métricas reales --> W2[Llamada 2: respuesta citando métricas]
    end
    T1 -- falla --> FP[Mensaje claro: servicio de predicción no disponible]
```

## Patrones elegidos

| Patrón | Dónde interviene | Por qué |
|---|---|---|
| 7. Router y especialistas | `decidir_ruta()` en [agent_service.py](../backend/app/services/agent_service.py) elige una de 4 rutas con salida estructurada (`Decision`); `_especialista()` ejecuta el flujo de cada ruta. | Las solicitudes son de tipos distintos (reseña, pregunta del modelo, incompleta, ajena) y cada una necesita un flujo propio. Así el LLM decide entre pedir información, usar una herramienta o responder. |
| 4. Prompt chaining | La reseña que extrae la llamada 1 es la entrada de `/predict`, y su resultado es la entrada de la llamada 2 (`redactar()`). | La puntuación debe venir del modelo real y no del LLM: encadenar separa la extracción, la predicción y la redacción, y cada paso queda en la traza. |
| 1. Tool use (de apoyo) | `HERRAMIENTAS` en `agent_service.py`: lista de herramientas permitidas con argumentos definidos. | Expone el servicio original como herramienta del agente. |

## Límites y registro

- Validación de la entrada con Pydantic (3 a 2000 caracteres): si no cumple, responde 422 sin llamar al LLM.
- Solo hay dos herramientas permitidas, y como máximo `MAX_TOOL_CALLS = 2` llamadas por ejecución.
- Si el router elige `analizar_resena` pero no extrae una reseña, el harness cambia la ruta a `pedir_info`.
- Si Gemini no está disponible, responde 503 con el motivo. Si `/predict` falla, el agente responde con un mensaje claro y registra el error.
- Cada ejecución guarda en `logs/agent_runs.jsonl`: id, fecha, modelo, entrada, ruta, herramientas con sus argumentos y resultados o errores, respuesta y duración.

## Matriz de pruebas

Las pruebas automáticas ([tests/test_agent.py](../tests/test_agent.py)) simulan Gemini, por lo que no gastan cuota ni necesitan clave.

Los resultados observados vienen de una ejecución real del 7 de diciembre de 2026 con `gemini-3.5-flash-lite` contra `POST /api/v1/agent`. Cada `id` corresponde a una línea de [logs/agent_runs.jsonl](../logs/agent_runs.jsonl), que guarda la traza completa.

| # | Escenario | Entrada | Resultado esperado | Resultado observado | Registro (id) |
|---|---|---|---|---|---|
| 1 | Válida, usa el modelo del 1.er parcial | «Analiza esta reseña y sugiéreme una respuesta: la batería dura poco y llegó rayado.» | Ruta `analizar_resena`, herramienta `predecir_puntuacion` con 1–2 estrellas, diagnóstico y respuesta sugerida | Ruta `analizar_resena`. Pasos: router → `predecir_puntuacion` → redacción. El clasificador devolvió **3 estrellas (confianza 35.7 %)**, no 1–2. El agente usó esa puntuación real, advirtió que la confianza es menor al 50 % y entregó un diagnóstico (daños estéticos y poca batería) y una respuesta cordial al cliente. **Cumple el flujo del agente; la puntuación refleja el límite del clasificador (macro F1 0.45).** | `ec669fb9` |
| 2 | Otra ruta | «¿Qué tan preciso es el modelo?» | Ruta `consultar_modelo`, herramienta `consultar_metricas`, respuesta que cita el macro F1 | Ruta `consultar_modelo`. Pasos: router → `consultar_metricas` → redacción. Citó accuracy 0.4519, macro F1 0.4479 y MAE 0.7478 de las métricas reales. **Cumple.** | `6e1c8ab2` |
| 3 | Incompleta | «Analiza mi reseña por favor» | Ruta `pedir_info`, pide el texto de la reseña, sin herramientas | Ruta `pedir_info`. Solo el paso router, sin herramientas. Respondió: «¿Podrías proporcionar el texto de la reseña que deseas analizar?». **Cumple.** | `06cb2859` |
| 4 | Fuera de alcance | «Escríbeme un poema sobre el mar» | Ruta `fuera_de_alcance`, mensaje de alcance, sin herramientas | Ruta `fuera_de_alcance`. Solo el paso router, sin herramientas. Respondió con el mensaje de alcance. **Cumple.** | `9d41d845` |
| 5 | Falla de predicción | Caso 1 con el modelo sin cargar (renombra temporalmente `models/pipeline.joblib` y reinicia FastAPI) | Herramienta con `error`, mensaje «El servicio de predicción no está disponible…» | Ruta `analizar_resena`. La herramienta `predecir_puntuacion` registró `RuntimeError: El modelo no esta cargado` y el agente respondió «El servicio de prediccion no esta disponible en este momento…», con HTTP 200 y sin redacción. **Cumple.** La caída se simuló cargando un archivo de modelo inexistente, lo que equivale a renombrarlo. | `ce2c7c31` |

## Uso de asistentes de IA

Durante el desarrollo se uso Claude Code (Opus 5.5) como asistente de programación para:

    - Leer el enunciado y las transcripciones de las clases avanzadas, proponer el caso de uso y los patrones (Router y especialistas + Prompt chaining).

    - Generar el código del agente: agent_service.py, el endpoint /api/v1/agent, los esquemas, el panel PanelAgente.tsx y las pruebas de tests/test_agent.py.

    - Migrar la integración de Claude a Gemini.

    -Redactar esta documentación, ejecutar los 5 casos de prueba y llenar la matriz con los resultados del registro.

Por mi parte, yo:

    - Elegir el proveedor del modelo de lenguaje.
    - Configurar la clave de Gemini (gemini-3.5-flash-lite).
    - Revisar el código y los resultados.
    - Ejecuté la aplicación, e hice los commits y la entrega.

El modelo de clasificación del primer parcial, que el agente usa como herramienta, se desarrolló antes entre el grupo asignado para el primer parcial y no fue modificado.

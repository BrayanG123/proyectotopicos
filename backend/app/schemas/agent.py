from typing import Annotated, Any
from pydantic import BaseModel, ConfigDict, StringConstraints

AgentMessage = Annotated[str, StringConstraints(strip_whitespace=True,
                                                min_length=3, max_length=2000)]


class AgentRequest(BaseModel):
    message: AgentMessage

    model_config = ConfigDict(json_schema_extra={"example": {
        "message": "Analiza esta reseña: la bateria dura poco y llego rayado"}})


class AgentResponse(BaseModel):
    """Respuesta del agente con la ruta elegida y la traza de la ejecucion."""
    id: str
    ruta: str
    respuesta: str
    prediccion: dict[str, Any] | None
    traza: list[dict[str, Any]]

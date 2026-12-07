from fastapi import APIRouter, HTTPException, status
from app.schemas.agent import AgentRequest, AgentResponse
from app.services import agent_service

router = APIRouter(tags=["Agent"])


@router.post("/agent", response_model=AgentResponse,
             summary="Agente de reseñas (router + prompt chaining)",
             responses={503: {"description": "El modelo de lenguaje no esta disponible"}})
def run_agent(request: AgentRequest):
    try:
        return agent_service.ejecutar(request.message)
    except agent_service.LLMNoDisponible as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail=f"El agente no esta disponible: {e}")

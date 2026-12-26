from fastapi import APIRouter

router = APIRouter(prefix="/agent", tags=["agent"])


@router.get("/status")
async def agent_status():
    """Kiểm tra trạng thái agent."""
    return {"status": "ready", "agent": "HomeMatch LangGraph Extraction Agent"}

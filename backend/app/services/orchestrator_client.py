"""Job Hunter AI services layer."""

from app.config import settings
import httpx


class OrchestratorClient:
    """Optional client to integrate with Local AI Orchestrator."""

    def __init__(self) -> None:
        self.base_url = settings.orchestrator_api_url
        self.api_key = settings.orchestrator_api_key

    def is_configured(self) -> bool:
        return bool(self.base_url)

    async def register_project(self, project_data: dict) -> dict | None:
        if not self.is_configured():
            return None
        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        async with httpx.AsyncClient() as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/api/projects",
                    json=project_data,
                    headers=headers,
                    timeout=10.0,
                )
                if resp.status_code in (200, 201):
                    return resp.json()
            except Exception:
                return None
        return None

    async def health_check(self) -> bool:
        if not self.is_configured():
            return False
        async with httpx.AsyncClient() as client:
            try:
                resp = await client.get(f"{self.base_url}/api/health", timeout=5.0)
                return resp.status_code == 200
            except Exception:
                return False


orchestrator_client = OrchestratorClient()

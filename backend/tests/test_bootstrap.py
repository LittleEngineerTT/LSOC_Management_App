import asyncio

import httpx

from app.main import app


def test_health_and_versioned_contract() -> None:
    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/api/v1/health")).status_code == 200
            schema = (await client.get("/api/openapi.json")).json()
            assert "/api/v1/auth/login" in schema["paths"]
            docs = await client.get("/api/docs")
            assert docs.status_code == 200 and "/api/openapi.json" in docs.text
            # Anciennes adresses : redirigées sous /api, que le reverse proxy transmet à l’API.
            for old, new in [("/docs", "/api/docs"), ("/openapi.json", "/api/openapi.json")]:
                moved = await client.get(old)
                assert moved.status_code == 307 and moved.headers["location"] == new

    asyncio.run(check())


def test_planning_requires_authentication() -> None:
    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/api/v1/events")).status_code == 401

    asyncio.run(check())

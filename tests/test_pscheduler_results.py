"""Tests for retrieving pScheduler results without a live service."""

from contextlib import asynccontextmanager
from typing import AsyncIterator, Callable, List

import httpx
import pytest

from perfsonar_mcp.pscheduler import PSchedulerClient


@asynccontextmanager
async def mocked_scheduler(
    handler: Callable[[httpx.Request], httpx.Response],
) -> AsyncIterator[PSchedulerClient]:
    """Provide a scheduler client backed by an in-memory HTTP transport."""
    client = PSchedulerClient("https://scheduler.example/pscheduler")
    await client.client.aclose()
    client.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        yield client
    finally:
        await client.close()


@pytest.mark.parametrize(
    ("status_code", "body"),
    [(404, None), (200, []), (200, {"runs": []})],
)
@pytest.mark.asyncio
async def test_task_without_runs_has_no_result(
    status_code: int, body: object
) -> None:
    """A missing or empty run list means the task has no result yet."""
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(status_code, json=body)

    async with mocked_scheduler(handler) as client:
        result = await client.get_result("/tasks/task-1")

    assert result is None
    assert requests == ["https://scheduler.example/pscheduler/tasks/task-1/runs"]


@pytest.mark.asyncio
async def test_task_result_uses_latest_run_with_embedded_result() -> None:
    """Resolve the latest run and accept a result even if state is running."""
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.path.endswith("/tasks/task-1/runs"):
            return httpx.Response(
                200,
                json={"runs": ["/runs/old", "/runs/latest"]},
            )
        assert request.url.path == "/pscheduler/runs/latest"
        return httpx.Response(
            200,
            json={
                "state": "running",
                "result": {"succeeded": True, "result": {"value": 42}},
            },
        )

    async with mocked_scheduler(handler) as client:
        result = await client.get_result("/tasks/task-1")

    assert result is not None
    assert result.succeeded is True
    assert result.result == {"value": 42}
    assert requests == [
        "https://scheduler.example/pscheduler/tasks/task-1/runs",
        "https://scheduler.example/pscheduler/runs/latest",
    ]


@pytest.mark.asyncio
async def test_running_run_without_result_does_not_fetch_result_endpoint() -> None:
    """A running run without an embedded result is not ready."""
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, json={"state": "running"})

    async with mocked_scheduler(handler) as client:
        result = await client.get_result("/runs/run-1")

    assert result is None
    assert requests == ["https://scheduler.example/pscheduler/runs/run-1"]


@pytest.mark.parametrize("status_code", [202, 404])
@pytest.mark.asyncio
async def test_finished_run_without_available_result(
    status_code: int,
) -> None:
    """A finished run can still have an unavailable result endpoint."""
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.path.endswith("/result"):
            return httpx.Response(status_code)
        return httpx.Response(200, json={"state": "finished"})

    async with mocked_scheduler(handler) as client:
        result = await client.get_result("/runs/run-1")

    assert result is None
    assert requests == [
        "https://scheduler.example/pscheduler/runs/run-1",
        "https://scheduler.example/pscheduler/runs/run-1/result",
    ]


@pytest.mark.asyncio
async def test_result_endpoint_server_error_is_reported() -> None:
    """A server error is not mistaken for a result that is not ready."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/result"):
            return httpx.Response(500, text="server error")
        return httpx.Response(200, json={"state": "finished"})

    async with mocked_scheduler(handler) as client:
        with pytest.raises(Exception, match="Failed to get test result: 500"):
            await client.get_result("/runs/run-1")


@pytest.mark.parametrize(
    "url",
    [
        "http://scheduler.example/pscheduler/runs/1",
        "https://scheduler.example:8443/pscheduler/runs/1",
        "https://evil.example/pscheduler/runs/1",
        "https://evil.example/pscheduler/tasks/1",
        "https://scheduler.example.evil.example/pscheduler/runs/1",
        "https://scheduler.example@evil.example/pscheduler/runs/1",
        "https://user@scheduler.example/pscheduler/runs/1",
        "//evil.example/pscheduler/runs/1",
        "ftp://scheduler.example/pscheduler/runs/1",
        "https://scheduler.example/admin",
        "/../admin",
        "/%2e%2e/admin",
        "/%252e%252e/admin",
        "/runs%2f..%2fadmin",
        "/runs/1%00",
        "/runs/1%3fnext=evil",
        "/runs/1?next=https://evil.example",
        "/runs/1#fragment",
        "/runs/1\\@evil.example",
        "\nhttps://scheduler.example/pscheduler/runs/1",
    ],
)
@pytest.mark.parametrize("method", ["get_run_status", "get_result"])
@pytest.mark.asyncio
async def test_untrusted_urls_are_rejected_without_requests(url: str, method: str) -> None:
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, json={"state": "running"})

    async with mocked_scheduler(handler) as client:
        with pytest.raises(ValueError, match="pScheduler URL"):
            await getattr(client, method)(url)
    assert requests == []


@pytest.mark.asyncio
async def test_untrusted_run_from_task_is_rejected() -> None:
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, json=["https://evil.example/runs/1"])

    async with mocked_scheduler(handler) as client:
        with pytest.raises(ValueError, match="pScheduler URL"):
            await client.get_result("/tasks/task-1")
    assert requests == ["https://scheduler.example/pscheduler/tasks/task-1/runs"]


@pytest.mark.parametrize("url", ["/runs/1", "https://SCHEDULER.example:443/pscheduler/runs/1"])
@pytest.mark.asyncio
async def test_trusted_run_status_urls(url: str) -> None:
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, json={"state": "running"})

    async with mocked_scheduler(handler) as client:
        status = await client.get_run_status(url)
    assert status.state == "running"
    assert requests == ["https://scheduler.example/pscheduler/runs/1"]


@pytest.mark.parametrize("url", ["/runs/1", "/tasks/task-1"])
@pytest.mark.asyncio
async def test_redirect_is_not_followed(url: str) -> None:
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/"})

    async with mocked_scheduler(handler) as client:
        client.client.follow_redirects = True
        with pytest.raises(Exception, match="302"):
            await client.get_result(url)
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_result_endpoint_redirect_is_not_followed() -> None:
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.path.endswith("/result"):
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/"})
        return httpx.Response(200, json={"state": "finished"})

    async with mocked_scheduler(handler) as client:
        client.client.follow_redirects = True
        with pytest.raises(Exception, match="Failed to get test result: 302"):
            await client.get_result("/runs/run-1")
    assert requests == [
        "https://scheduler.example/pscheduler/runs/run-1",
        "https://scheduler.example/pscheduler/runs/run-1/result",
    ]

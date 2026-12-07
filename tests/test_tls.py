"""Tests for certificate verification settings on perfSONAR clients."""

import ssl
from unittest.mock import Mock

import certifi
import httpx
import pytest

from perfsonar_mcp.client import PerfSONARClient
from perfsonar_mcp.lookup import LookupServiceClient
from perfsonar_mcp.pscheduler import PSchedulerClient
from perfsonar_mcp.types import PerfSONARConfig


@pytest.fixture
def client_factory(request):
    return request.param


@pytest.fixture(autouse=True)
def clear_tls_settings(monkeypatch):
    monkeypatch.delenv("PERFSONAR_TLS_VERIFY", raising=False)
    monkeypatch.delenv("PERFSONAR_CA_BUNDLE", raising=False)


@pytest.mark.parametrize(
    "client_factory",
    [
        lambda: PerfSONARClient(PerfSONARConfig(host="example.com")),
        lambda: LookupServiceClient("https://example.com/lookup"),
        lambda: PSchedulerClient("https://example.com/pscheduler"),
    ],
    indirect=True,
    ids=["archive", "lookup", "pscheduler"],
)
class TestClientTLS:
    def test_verifies_by_default(self, client_factory, monkeypatch):
        async_client = Mock()
        monkeypatch.setattr(httpx, "AsyncClient", async_client)

        client_factory()

        assert async_client.call_args.kwargs["verify"] is True

    def test_custom_ca_bundle(self, client_factory, monkeypatch):
        async_client = Mock()
        monkeypatch.setattr(httpx, "AsyncClient", async_client)
        monkeypatch.setenv("PERFSONAR_CA_BUNDLE", certifi.where())

        client_factory()

        context = async_client.call_args.kwargs["verify"]
        assert isinstance(context, ssl.SSLContext)
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname
        assert context.cert_store_stats()["x509_ca"] > 0

    @pytest.mark.parametrize("value", ["false", "0", "NO", " off "])
    def test_explicit_opt_out(self, client_factory, monkeypatch, caplog, value):
        async_client = Mock()
        monkeypatch.setattr(httpx, "AsyncClient", async_client)
        monkeypatch.setenv("PERFSONAR_TLS_VERIFY", value)
        monkeypatch.setenv("PERFSONAR_CA_BUNDLE", "/nonexistent/ca.pem")

        client_factory()

        assert async_client.call_args.kwargs["verify"] is False
        assert "verification is disabled" in caplog.text

    @pytest.mark.parametrize("value", ["true", "1", "YES", " on "])
    def test_explicit_opt_in(self, client_factory, monkeypatch, value):
        async_client = Mock()
        monkeypatch.setattr(httpx, "AsyncClient", async_client)
        monkeypatch.setenv("PERFSONAR_TLS_VERIFY", value)

        client_factory()

        assert async_client.call_args.kwargs["verify"] is True

    @pytest.mark.parametrize("value", ["", "flase"])
    def test_invalid_boolean_fails_closed(self, client_factory, monkeypatch, value):
        async_client = Mock()
        monkeypatch.setattr(httpx, "AsyncClient", async_client)
        monkeypatch.setenv("PERFSONAR_TLS_VERIFY", value)

        with pytest.raises(ValueError, match="PERFSONAR_TLS_VERIFY"):
            client_factory()
        async_client.assert_not_called()

    def test_invalid_ca_bundle_fails_closed(self, client_factory, monkeypatch, tmp_path):
        async_client = Mock()
        monkeypatch.setattr(httpx, "AsyncClient", async_client)
        monkeypatch.setenv("PERFSONAR_CA_BUNDLE", str(tmp_path / "missing.pem"))

        with pytest.raises(OSError):
            client_factory()
        async_client.assert_not_called()

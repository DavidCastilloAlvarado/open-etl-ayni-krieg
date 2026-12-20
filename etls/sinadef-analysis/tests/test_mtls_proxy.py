from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from mtls_proxy import MTLSProxyAdapter, build_proxy_session


def test_build_proxy_session_mounts_mtls_adapter():
    proxy_context = MagicMock()
    with patch("mtls_proxy.build_proxy_ssl_context", return_value=proxy_context):
        session = build_proxy_session(
            "https://proxy.example.com:18443",
            Path("ca.crt"),
            Path("client.crt"),
            Path("client.key"),
        )

    try:
        assert session.trust_env is False
        assert session.proxies["https"] == "https://proxy.example.com:18443"
        assert isinstance(session.adapters["https://"], MTLSProxyAdapter)
    finally:
        session.close()


def test_build_proxy_session_requires_https():
    with pytest.raises(ValueError, match="https://"):
        build_proxy_session(
            "http://proxy.example.com:18443",
            Path("ca.crt"),
            Path("client.crt"),
            Path("client.key"),
        )


def test_proxy_manager_uses_mtls_context():
    proxy_context = MagicMock()
    adapter = MTLSProxyAdapter(proxy_context)
    fake_manager = object()

    with patch("mtls_proxy.proxy_from_url", return_value=fake_manager) as proxy_from_url:
        manager = adapter.proxy_manager_for("https://proxy.example.com:18443")

    assert manager is fake_manager
    assert proxy_from_url.call_args.kwargs["proxy_ssl_context"] is proxy_context

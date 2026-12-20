import os
import ssl
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.poolmanager import proxy_from_url

from utils import get_secret_bytes


class MTLSProxyAdapter(HTTPAdapter):
    """Route requests through an HTTPS proxy that requires a client certificate."""

    def __init__(self, proxy_ssl_context: ssl.SSLContext, **kwargs: Any) -> None:
        self._proxy_ssl_context = proxy_ssl_context
        super().__init__(**kwargs)

    def proxy_manager_for(self, proxy: str, **proxy_kwargs: Any) -> Any:
        if proxy in self.proxy_manager:
            return self.proxy_manager[proxy]

        manager = self.proxy_manager[proxy] = proxy_from_url(
            proxy,
            proxy_headers=self.proxy_headers(proxy),
            proxy_ssl_context=self._proxy_ssl_context,
            num_pools=self._pool_connections,
            maxsize=self._pool_maxsize,
            block=self._pool_block,
            **proxy_kwargs,
        )
        return manager


def build_proxy_ssl_context(
    ca_path: Path, client_cert_path: Path, client_key_path: Path
) -> ssl.SSLContext:
    """Build an SSL context that authenticates to the proxy with mTLS."""
    context = ssl.create_default_context(cafile=str(ca_path))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True
    context.load_cert_chain(
        certfile=str(client_cert_path),
        keyfile=str(client_key_path),
    )
    return context


def build_proxy_session(
    proxy_url: str,
    ca_path: Path,
    client_cert_path: Path,
    client_key_path: Path,
) -> requests.Session:
    """Create a requests session that uses the mTLS forward proxy."""
    if not proxy_url.lower().startswith("https://"):
        raise ValueError("mTLS proxy URL must start with https://")

    session = requests.Session()
    # Do not mix the proxy with ambient HTTP_PROXY/HTTPS_PROXY settings.
    session.trust_env = False
    session.mount(
        "https://",
        MTLSProxyAdapter(build_proxy_ssl_context(ca_path, client_cert_path, client_key_path)),
    )
    session.proxies.update({"https": proxy_url})
    return session


def _write_secret(secret_name: str, path: Path) -> None:
    data = get_secret_bytes(secret_name)
    file_descriptor = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
        0o600,
    )
    with os.fdopen(file_descriptor, "wb") as secret_file:
        secret_file.write(data)


@contextmanager
def mtls_proxy_session(
    proxy_url: str,
    ca_secret: str,
    client_cert_secret: str,
    client_key_secret: str,
) -> Iterator[requests.Session]:
    """Yield a session using credentials fetched from Secret Manager.

    The certificate files only exist for the lifetime of the session. The
    private key is written with owner-only permissions and removed afterwards.
    """
    with tempfile.TemporaryDirectory(prefix="sinadef-mtls-") as temp_dir:
        cert_dir = Path(temp_dir)
        ca_path = cert_dir / "ca.crt"
        client_cert_path = cert_dir / "client.crt"
        client_key_path = cert_dir / "client.key"

        _write_secret(ca_secret, ca_path)
        _write_secret(client_cert_secret, client_cert_path)
        _write_secret(client_key_secret, client_key_path)

        session = build_proxy_session(
            proxy_url,
            ca_path,
            client_cert_path,
            client_key_path,
        )
        try:
            yield session
        finally:
            session.close()

"""Encrypted Credentials Vault backed by KDE KWallet / org.freedesktop.secrets.

Zero plaintext credentials are ever written to disk.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
from typing import Protocol

logger = logging.getLogger(__name__)


class SecretBackend(Protocol):
    def get_password(self, service: str, key: str) -> str | None: ...
    def set_password(self, service: str, key: str, value: str) -> None: ...
    def delete_password(self, service: str, key: str) -> None: ...


class InMemorySecretBackend:
    """Ephemeral in-memory backend for headless unit tests."""

    def __init__(self) -> None:
        self._store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, key: str) -> str | None:
        return self._store.get((service, key))

    def set_password(self, service: str, key: str, value: str) -> None:
        self._store[(service, key)] = value

    def delete_password(self, service: str, key: str) -> None:
        self._store.pop((service, key), None)


class SecretsVault:
    """Async KDE KWallet / SecretService credential manager."""

    SERVICE_PREFIX = "smart-widgets"

    def __init__(self, backend: SecretBackend | None = None) -> None:
        self._backend = backend

    def _service_name(self, service: str) -> str:
        return service if service.startswith(self.SERVICE_PREFIX) else f"{self.SERVICE_PREFIX}:{service}"

    async def get_secret(self, service: str, key: str) -> str | None:
        svc = self._service_name(service)
        if self._backend is not None:
            return self._backend.get_password(svc, key)
        return await asyncio.to_thread(self._sync_get, svc, key)

    async def set_secret(self, service: str, key: str, value: str) -> None:
        svc = self._service_name(service)
        if self._backend is not None:
            self._backend.set_password(svc, key, value)
            return
        await asyncio.to_thread(self._sync_set, svc, key, value)

    async def delete_secret(self, service: str, key: str) -> None:
        svc = self._service_name(service)
        if self._backend is not None:
            self._backend.delete_password(svc, key)
            return
        await asyncio.to_thread(self._sync_delete, svc, key)

    @staticmethod
    def _sync_get(svc: str, key: str) -> str | None:
        try:
            import keyring  # type: ignore[import-not-found]
            return keyring.get_password(svc, key)
        except ImportError:
            pass
        if shutil.which("secret-tool"):
            import subprocess
            proc = subprocess.run(
                ["secret-tool", "lookup", "service", svc, "account", key],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout.strip()
        logger.debug("No keyring/secret-tool backend available for get_secret(%s, %s)", svc, key)
        return None

    @staticmethod
    def _sync_set(svc: str, key: str, value: str) -> None:
        try:
            import keyring  # type: ignore[import-not-found]
            keyring.set_password(svc, key, value)
            return
        except ImportError:
            pass
        if shutil.which("secret-tool"):
            import subprocess
            subprocess.run(
                ["secret-tool", "store", "--label", f"{svc}/{key}", "service", svc, "account", key],
                input=value,
                text=True,
                check=True,
            )
            return
        raise RuntimeError(
            "Neither python-keyring nor secret-tool is installed; cannot persist secret securely."
        )

    @staticmethod
    def _sync_delete(svc: str, key: str) -> None:
        try:
            import keyring  # type: ignore[import-not-found]
            keyring.delete_password(svc, key)
            return
        except Exception:
            pass
        if shutil.which("secret-tool"):
            import subprocess
            subprocess.run(
                ["secret-tool", "clear", "service", svc, "account", key],
                check=False,
            )


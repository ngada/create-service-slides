"""Secure secret resolution via Google Cloud Secret Manager with env fallback.

Zero credentials or API keys are hardcoded anywhere in this codebase. In cloud
deployments (`USE_SECRET_MANAGER=true`), secrets are fetched directly from
Google Cloud Secret Manager; in local development and CI, values resolve from
process environment variables or a gitignored `.env` file.
"""

from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)


class SecretResolutionError(RuntimeError):
    """Raised when a mandatory secret cannot be resolved securely."""


class SecretManagerProvider:
    """Resolves application secrets from Google Cloud Secret Manager or env vars."""

    def __init__(
        self,
        *,
        project_id: str | None = None,
        use_secret_manager: bool = False,
        client: Any | None = None,
    ) -> None:
        self._project_id = project_id or os.getenv("GCP_PROJECT_ID", "")
        self._use_secret_manager = use_secret_manager
        self._client = client
        self._cache: dict[tuple[str, str | None], str | None] = {}

    def _get_gcp_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from google.cloud import secretmanager  # type: ignore[import-untyped]
        except ImportError as exc:
            raise SecretResolutionError(
                "google-cloud-secret-manager is required when USE_SECRET_MANAGER=true."
            ) from exc
        self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def get_secret(
        self,
        secret_name: str,
        *,
        env_var: str | None = None,
        version: str = "latest",
        default: str | None = None,
        required: bool = False,
    ) -> str | None:
        """Fetch a secret from Google Cloud Secret Manager or fallback env var.

        Args:
            secret_name: Logical secret ID in Google Cloud Secret Manager
                (e.g., ``gemini-api-key``).
            env_var: Environment variable name to check when Secret Manager is
                disabled or unavailable (defaults to uppercased ``secret_name``
                with hyphens replaced by underscores).
            version: Secret version identifier (defaults to ``"latest"``).
            default: Optional fallback value if the secret is optional and unset.
            required: If True, raises ``SecretResolutionError`` when unset.

        Returns:
            The resolved secret string, or ``default`` if optional and unset.
        """
        env_key = env_var or secret_name.upper().replace("-", "_")

        if self._use_secret_manager and self._project_id:
            resource_name = (
                f"projects/{self._project_id}/secrets/{secret_name}/versions/{version}"
            )
            try:
                client = self._get_gcp_client()
                response = client.access_secret_version(request={"name": resource_name})
                payload = response.payload.data.decode("utf-8").strip()
                if payload:
                    return payload
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "secret_manager_lookup_failed",
                    extra={
                        "event_type": "secret_lookup_fallback",
                        "metadata": {
                            "secret_name": secret_name,
                            "error_type": type(exc).__name__,
                        },
                    },
                )

        env_value = os.getenv(env_key)
        if env_value is not None and env_value.strip() != "":
            return env_value.strip()

        if required:
            raise SecretResolutionError(
                f"Required secret '{secret_name}' (env: {env_key}) is not configured. "
                "Provision it in Google Cloud Secret Manager or export it in your local .env."
            )
        return default

    def get_cached_secret(
        self,
        secret_name: str,
        *,
        env_var: str | None = None,
        default: str | None = None,
    ) -> str | None:
        """Cached wrapper around ``get_secret`` to avoid redundant RPC calls."""
        cache_key = (secret_name, env_var)
        if cache_key not in self._cache:
            self._cache[cache_key] = self.get_secret(
                secret_name, env_var=env_var, default=default
            )
        return self._cache[cache_key]

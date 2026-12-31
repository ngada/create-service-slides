"""Centralized application settings loaded cleanly from env and Secret Manager."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .model_router import ModelRouter
from .secrets import SecretManagerProvider

_SLIDES_URL_RE = re.compile(r"/presentation/d/([a-zA-Z0-9_-]+)")
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _load_dotenv_if_present(dotenv_path: Path) -> None:
    """Lightweight `.env` loader requiring zero extra runtime dependencies."""
    if not dotenv_path.is_file():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def extract_slides_id(url_or_id: str | None) -> str | None:
    """Extract a Google Slides presentation ID from a full URL or raw ID."""
    if not url_or_id:
        return None
    cleaned = url_or_id.strip()
    if not cleaned:
        return None
    match = _SLIDES_URL_RE.search(cleaned)
    if match:
        return match.group(1)
    return cleaned


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class AppSettings:
    """Immutable runtime settings for the Church Service Slide Builder."""

    project_root: Path = _PROJECT_ROOT
    gcp_project_id: str = ""
    gcp_location: str = "us-central1"
    use_secret_manager: bool = False
    use_vertex_ai_sessions: bool = False
    vertex_agent_engine_id: str = ""

    # Models
    model_pro: str = "gemini-2.5-pro"
    model_flash: str = "gemini-2.5-flash"

    # Worship Template & Song Sources
    sanitized_template_pptx: Path = field(
        default_factory=lambda: _PROJECT_ROOT / "templates" / "worship_template_sanitized.pptx"
    )
    template_blueprint_json: Path = field(
        default_factory=lambda: _PROJECT_ROOT / "templates" / "template_blueprint.json"
    )
    worship_template_slides_url: str | None = None
    worship_songs_dir: Path | None = None
    worship_songs_drive_folder_id: str | None = None
    bible_cache_dir: Path = field(
        default_factory=lambda: _PROJECT_ROOT / "data" / "bible_cache"
    )

    # Google Slides output
    google_slides_dry_run: bool = True
    google_oauth_credentials_path: str | None = None
    google_oauth_token_path: str | None = None

    # Persistence & Memory
    database_url: str = "sqlite+aiosqlite:///./.local_state/sessions.db"
    memory_db_path: Path = field(
        default_factory=lambda: _PROJECT_ROOT / ".local_state" / "church_memory.db"
    )

    # Guardrails & Observability
    enable_cloud_dlp: bool = False
    model_armor_template_name: str | None = None
    log_level: str = "INFO"
    otel_service_name: str = "create-service-slides"
    otel_exporter_otlp_endpoint: str | None = None

    # Web Chatbot UI
    web_host: str = "0.0.0.0"
    web_port: int = 8000
    upload_temp_dir: Path = field(
        default_factory=lambda: _PROJECT_ROOT / ".local_state" / "uploads"
    )

    @property
    def worship_template_slides_id(self) -> str | None:
        return extract_slides_id(self.worship_template_slides_url)

    @property
    def model_router(self) -> ModelRouter:
        return ModelRouter(pro_model=self.model_pro, flash_model=self.model_flash)

    @classmethod
    def from_env(cls, dotenv_path: Path | None = None) -> AppSettings:
        """Load settings from `.env`, environment variables, and Secret Manager."""
        _load_dotenv_if_present(dotenv_path or (_PROJECT_ROOT / ".env"))
        gcp_project = os.getenv("GCP_PROJECT_ID", "").strip()
        use_sm = _env_bool("USE_SECRET_MANAGER", False)
        secrets = SecretManagerProvider(
            project_id=gcp_project,
            use_secret_manager=use_sm,
        )

        # Hydrate API key securely into GOOGLE_API_KEY for google-genai if using Secret Manager
        if use_sm and not os.getenv("GOOGLE_API_KEY"):
            api_key = secrets.get_secret("gemini-api-key", env_var="GOOGLE_API_KEY")
            if api_key:
                os.environ["GOOGLE_API_KEY"] = api_key

        template_url = secrets.get_secret(
            "worship-template-slides-url",
            env_var="WORSHIP_TEMPLATE_SLIDES_URL",
        )
        songs_dir_raw = os.getenv("WORSHIP_SONGS_DIR", "").strip()
        songs_dir = Path(songs_dir_raw) if songs_dir_raw else None
        database_url = (
            secrets.get_secret("database-url", env_var="DATABASE_URL")
            or "sqlite+aiosqlite:///./.local_state/sessions.db"
        )
        model_armor_template = secrets.get_secret(
            "model-armor-template-name",
            env_var="MODEL_ARMOR_TEMPLATE_NAME",
        )

        return cls(
            project_root=_PROJECT_ROOT,
            gcp_project_id=gcp_project,
            gcp_location=os.getenv("GCP_LOCATION", "us-central1").strip(),
            use_secret_manager=use_sm,
            use_vertex_ai_sessions=_env_bool("USE_VERTEX_AI_SESSIONS", False),
            vertex_agent_engine_id=os.getenv("VERTEX_AGENT_ENGINE_ID", "").strip(),
            model_pro=os.getenv("MODEL_PRO", "gemini-2.5-pro").strip(),
            model_flash=os.getenv("MODEL_FLASH", "gemini-2.5-flash").strip(),
            worship_template_slides_url=template_url,
            worship_songs_dir=songs_dir,
            worship_songs_drive_folder_id=(
                os.getenv("WORSHIP_SONGS_DRIVE_FOLDER_ID", "").strip() or None
            ),
            google_slides_dry_run=_env_bool("GOOGLE_SLIDES_DRY_RUN", True),
            google_oauth_credentials_path=(
                os.getenv("GOOGLE_OAUTH_CREDENTIALS_PATH", "").strip() or None
            ),
            google_oauth_token_path=(
                os.getenv("GOOGLE_OAUTH_TOKEN_PATH", "").strip() or None
            ),
            database_url=database_url,
            memory_db_path=Path(
                os.getenv(
                    "MEMORY_DB_PATH",
                    str(_PROJECT_ROOT / ".local_state" / "church_memory.db"),
                )
            ),
            enable_cloud_dlp=_env_bool("ENABLE_CLOUD_DLP", False),
            model_armor_template_name=model_armor_template,
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
            otel_service_name=os.getenv(
                "OTEL_SERVICE_NAME", "create-service-slides"
            ).strip(),
            otel_exporter_otlp_endpoint=(
                os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip() or None
            ),
            web_host=os.getenv("WEB_HOST", "0.0.0.0").strip(),
            web_port=int(os.getenv("WEB_PORT", "8000")),
            upload_temp_dir=Path(
                os.getenv(
                    "UPLOAD_TEMP_DIR",
                    str(_PROJECT_ROOT / ".local_state" / "uploads"),
                )
            ),
        )


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Return cached singleton application settings."""
    return AppSettings.from_env()

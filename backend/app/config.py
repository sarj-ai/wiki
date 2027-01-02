from datetime import timedelta
from typing import Annotated, Literal, Self, override

from cryptography.fernet import Fernet
from pydantic import (
    Field,
    HttpUrl,
    PrivateAttr,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    NestedSecretsSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from app.database_config import DatabaseSettings
from app.document_settings import DocumentSettings
from app.identifiers import NonEmptyStr
from app.mcp.redirect_policy import McpRedirectPolicy
from app.runtime_config import (
    MAX_FERNET_ROTATION_KEYS,
    CloudTasksConfiguration,
    ConfiguredCloudTasks,
    DisabledCloudTasks,
    DisabledNativeMcp,
    EnabledNativeMcp,
    NativeMcpConfiguration,
    is_https_origin,
    require_cloud_tasks,
)
from app.skills.settings import SkillsSettings


DomainStr = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$"),
]
LogLevel = Literal["TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"]
ReleaseSha = Annotated[str, StringConstraints(pattern=r"^(?:dev|[0-9a-f]{40})$")]


def parse_fernet_keys(raw: str) -> list[str]:
    keys = [key for raw_key in raw.split(",") if (key := raw_key.strip())]
    if not keys:
        return []
    try:
        for k in keys:
            Fernet(k.encode())
    except ValueError, TypeError:
        return []
    return keys


class Settings(DatabaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        env_nested_delimiter="_",
        env_nested_max_split=1,
    )

    SECRET_KEY: Annotated[SecretStr, Field(min_length=32)]
    GOOGLE_CLIENT_ID: NonEmptyStr
    DRIVE_PICKER_KEY: SecretStr | None = None
    GOOGLE_CLIENT_SECRET: Annotated[SecretStr, Field(min_length=1)]
    GOOGLE_REDIRECT_URI: HttpUrl = HttpUrl("http://localhost:8000/auth/callback")
    FERNET_KEY: SecretStr
    CACHE_FERNET_KEY: SecretStr | None = None
    ALLOWED_DOMAIN: DomainStr = "sarj.ai"
    FRONTEND_URL: HttpUrl = HttpUrl("http://localhost:3000")
    COOKIE_DOMAIN: DomainStr | None = None
    LOG_JSON: bool = False
    LOG_LEVEL: LogLevel = "INFO"
    MAINTENANCE_MODE: bool = False
    API_DOCS_ENABLED: bool = False
    MCP_NATIVE_ENABLED: bool = False
    MCP_NATIVE_ISSUER: HttpUrl | None = None
    MCP_NATIVE_FERNET_KEYS: SecretStr | None = None
    MCP_NATIVE_LOCK_KEY: SecretStr | None = None
    MCP_NATIVE_LOOPBACK_PATHS: tuple[str, ...] = ()
    MCP_NATIVE_HTTPS_CALLBACKS: tuple[str, ...] = ()
    RELEASE_SHA: ReleaseSha = "dev"
    SIDEBAR_CACHE_TTL: Annotated[timedelta, Field(gt=timedelta(0))] = timedelta(minutes=10)
    GOOGLE_CLOUD_PROJECT: NonEmptyStr | None = None
    GEMINI_LOCATION: NonEmptyStr = "global"
    GEMINI_MODEL: NonEmptyStr = "gemini-3.5-flash-lite"
    GEMINI_REORGANIZATION_MODEL: NonEmptyStr = "gemini-3.5-flash"
    SKILLS: SkillsSettings = SkillsSettings()
    DOCUMENT: DocumentSettings = Field(default_factory=DocumentSettings)
    CLOUD_TASKS_QUEUE: NonEmptyStr | None = None
    CLOUD_TASKS_LOCATION: NonEmptyStr | None = None
    CLOUD_TASKS_TARGET_URL: NonEmptyStr | None = None
    CLOUD_TASKS_INVOKER_SERVICE_ACCOUNT: NonEmptyStr | None = None
    _cloud_tasks: CloudTasksConfiguration = PrivateAttr()
    _native_mcp: NativeMcpConfiguration = PrivateAttr()

    @property
    def cloud_tasks(self) -> CloudTasksConfiguration:
        return self._cloud_tasks

    @property
    def native_mcp(self) -> NativeMcpConfiguration:
        return self._native_mcp

    @classmethod
    @override
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return super().settings_customise_sources(
            settings_cls,
            init_settings,
            env_settings,
            dotenv_settings,
            NestedSecretsSettingsSource(file_secret_settings),
        )

    @property
    def frontend_origin(self) -> str:
        return str(self.FRONTEND_URL).rstrip("/")

    @model_validator(mode="after")
    def cloud_tasks_config_is_complete(self) -> Self:
        task_config = (
            self.CLOUD_TASKS_QUEUE,
            self.CLOUD_TASKS_LOCATION,
            self.CLOUD_TASKS_TARGET_URL,
            self.CLOUD_TASKS_INVOKER_SERVICE_ACCOUNT,
        )
        if any(value is not None for value in task_config) and not all(
            value is not None for value in task_config
        ):
            msg = "Cloud Tasks settings must be configured together"
            raise ValueError(msg)
        transform_config = (
            self.DOCUMENT.TRANSFORM_QUEUE,
            self.DOCUMENT.TRANSFORM_TARGET_URL,
        )
        if any(value is not None for value in transform_config) and not all(
            value is not None for value in task_config
        ):
            msg = "Document Transform requires the shared Cloud Tasks settings"
            raise ValueError(msg)
        if self.CLOUD_TASKS_QUEUE is None:
            self._cloud_tasks = DisabledCloudTasks()
        elif (
            self.GOOGLE_CLOUD_PROJECT is not None
            and self.CLOUD_TASKS_LOCATION is not None
            and self.CLOUD_TASKS_TARGET_URL is not None
            and self.CLOUD_TASKS_INVOKER_SERVICE_ACCOUNT is not None
        ):
            self._cloud_tasks = ConfiguredCloudTasks(
                project=self.GOOGLE_CLOUD_PROJECT,
                location=self.CLOUD_TASKS_LOCATION,
                queue=self.CLOUD_TASKS_QUEUE,
                target_url=self.CLOUD_TASKS_TARGET_URL,
                invoker_service_account=self.CLOUD_TASKS_INVOKER_SERVICE_ACCOUNT,
            )
        else:
            msg = "Configured Cloud Tasks require GOOGLE_CLOUD_PROJECT"
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def cookie_domain_matches_application_hosts(self) -> Self:
        if self.COOKIE_DOMAIN is None:
            return self
        frontend_host = self.FRONTEND_URL.host
        redirect_host = self.GOOGLE_REDIRECT_URI.host
        domain = self.COOKIE_DOMAIN
        if self.FRONTEND_URL.scheme != "https" or self.GOOGLE_REDIRECT_URI.scheme != "https":
            msg = "COOKIE_DOMAIN requires HTTPS frontend and OAuth callback URLs"
            raise ValueError(msg)
        if not all(
            host is not None and (host == domain or host.endswith(f".{domain}"))
            for host in (frontend_host, redirect_host)
        ):
            msg = "COOKIE_DOMAIN must contain both the frontend and OAuth callback hosts"
            raise ValueError(msg)
        return self

    @field_validator(
        "FERNET_KEY", "CACHE_FERNET_KEY", "MCP_NATIVE_FERNET_KEYS", "MCP_NATIVE_LOCK_KEY"
    )
    @classmethod
    def fernet_keys_valid(cls, v: SecretStr | None) -> SecretStr | None:
        if v is None:
            return None
        keys = parse_fernet_keys(v.get_secret_value())
        if not keys:
            msg = "must be a comma-separated list of valid Fernet keys"
            raise ValueError(msg)
        if len(keys) != len(set(keys)):
            msg = "must contain unique Fernet keys"
            raise ValueError(msg)
        if len(keys) > MAX_FERNET_ROTATION_KEYS:
            msg = "must contain at most three Fernet keys"
            raise ValueError(msg)
        return v

    @model_validator(mode="after")
    def native_mcp_configuration_is_explicit(self) -> Self:
        redirects = McpRedirectPolicy(
            self.MCP_NATIVE_LOOPBACK_PATHS, self.MCP_NATIVE_HTTPS_CALLBACKS
        )
        if not self.MCP_NATIVE_ENABLED:
            self._native_mcp = DisabledNativeMcp()
            return self
        issuer = self.MCP_NATIVE_ISSUER
        if (
            issuer is None
            or self.MCP_NATIVE_FERNET_KEYS is None
            or self.MCP_NATIVE_LOCK_KEY is None
        ):
            msg = "Native MCP requires an explicit issuer and independent encryption and lock keys"
            raise ValueError(msg)
        frontend = self.FRONTEND_URL
        callback = self.GOOGLE_REDIRECT_URI
        if (
            not is_https_origin(frontend)
            or callback.scheme != "https"
            or issuer.host != callback.host
            or issuer.port != callback.port
        ):
            msg = (
                "Native MCP requires a fixed HTTPS API issuer and same-site trusted frontend origin"
            )
            raise ValueError(msg)
        if self.COOKIE_DOMAIN is None:
            msg = "Native MCP requires an explicit same-site cookie domain"
            raise ValueError(msg)
        keys = parse_fernet_keys(self.MCP_NATIVE_FERNET_KEYS.get_secret_value())
        lock_keys = parse_fernet_keys(self.MCP_NATIVE_LOCK_KEY.get_secret_value())
        existing = parse_fernet_keys(self.FERNET_KEY.get_secret_value())
        if self.CACHE_FERNET_KEY is not None:
            existing.extend(parse_fernet_keys(self.CACHE_FERNET_KEY.get_secret_value()))
        existing.append(self.SECRET_KEY.get_secret_value())
        if len(lock_keys) != 1 or not set(keys + lock_keys).isdisjoint(existing):
            msg = "Native MCP encryption and stable lock keys must be distinct from all Wiki keys"
            raise ValueError(msg)
        document_queue = self.DOCUMENT.queue
        if document_queue.kind == "disabled" or self.cloud_tasks.kind == "disabled":
            msg = "Native MCP requires the existing Cloud Tasks and document transformation queues"
            raise ValueError(msg)
        (lock_key,) = lock_keys
        self._native_mcp = EnabledNativeMcp(
            issuer=issuer,
            fernet_keys=tuple(SecretStr(key) for key in keys),
            lock_key=SecretStr(lock_key),
            redirects=redirects,
            tasks=require_cloud_tasks(self.cloud_tasks),
            document_tasks=document_queue,
        )
        return self


def load_environment_settings[SettingsModel: BaseSettings](
    model: type[SettingsModel], *, load_dotenv: bool = True
) -> SettingsModel:
    return model() if load_dotenv else model(_env_file=None)


settings = load_environment_settings(Settings)


def settings_dep() -> Settings:
    return settings


def document_transform_in_place_enabled() -> bool:
    return settings.DOCUMENT.TRANSFORM_IN_PLACE_ENABLED

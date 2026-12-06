import os
import sys
import logging
import re
from dataclasses import dataclass, field as dataclass_field
from typing import Any, Callable, List, Dict, Optional
from pydantic import Field, ValidationError, field_validator, model_validator

from pydantic_settings import BaseSettings, SettingsConfigDict

_config_log = logging.getLogger("Core:Config")

# Fields whose shipped default is a development-only placeholder. Using any of
# these in a non-dev deployment is rejected at startup (see _enforce_secure_defaults).
_INSECURE_DEFAULTS: Dict[str, str] = {
    "STORAGE_SECRET": "dev_secret_only",
    "DB_PASSWORD": "secret",
    "LYNDRIX_ADMIN_PASSWORD": "lyndrix",
    "LYNDRIX_BOT_PASSWORD": "lyndrix-bot",
}


DEFAULT_HOME_ROUTE = "/dashboard"
_HOME_ROUTE_MAX_CHARS = 200


def validate_home_route(value: Any) -> str:
    """Return ``value`` when it is a safe in-app path, else raise ``ValueError``.

    Accepts a single leading ``/`` path: no ``//`` prefix (protocol-relative URL),
    no scheme, no whitespace or control characters, no ``..`` segment, at most
    200 characters.
    """
    if not isinstance(value, str) or not value:
        raise ValueError("HOME_ROUTE must be a non-empty path starting with '/'")
    if len(value) > _HOME_ROUTE_MAX_CHARS:
        raise ValueError(f"HOME_ROUTE must be at most {_HOME_ROUTE_MAX_CHARS} characters")
    if not value.startswith("/") or value.startswith("//"):
        raise ValueError("HOME_ROUTE must start with a single '/'")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value) or "\\" in value:
        raise ValueError("HOME_ROUTE must not contain whitespace, control characters or backslashes")
    if "://" in value or re.match(r"^/[A-Za-z][A-Za-z0-9+.-]*:", value):
        raise ValueError("HOME_ROUTE must be an in-app path, not a URL")
    if ".." in value.split("?", 1)[0].split("#", 1)[0].split("/"):
        raise ValueError("HOME_ROUTE must not contain '..' segments")
    return value


class Settings(BaseSettings):
    """
    Central configuration for Lyndrix Core.
    Reads from environment variables, then .env file, then Vault.
    """
    # --- APP INFO ---
    APP_NAME: str = "Lyndrix Core"
    ENV_TYPE: str = Field(default="dev")
    LOG_LEVEL: str = "INFO"
    APP_TITLE: str = "LYNDRIX - DEVELOPER MODE"
    THEME_ENGINE_ENABLED: bool = True
    THEME_DB_OVERRIDES_ENABLED: bool = False
    DEFAULT_THEME_ID: str = "default"
    # In-app path of the start page ("/" in the shell redirects here). Validated
    # by ``validate_home_route``; an invalid stored/env value falls back to /dashboard.
    HOME_ROUTE: str = DEFAULT_HOME_ROUTE
    # --- SERVER ---
    PORT: int = 8081
    STORAGE_SECRET: str = "dev_secret_only"

    # --- PATHS (Cloud Native) ---
    STORAGE_DIR: str = "/data/storage"
    SECURITY_DIR: str = "/data/security"
    LOGS_DIR: str = "/app/logs"
    PLUGINS_DIR: str = "/app/plugins"

    # --- DATABASE ---
    DB_HOST: str = "db"
    DB_USER: str = "admin"
    DB_PASSWORD: str = "secret"
    DB_NAME: str = "lyndrix_db"
    # Cap for a single SQL statement on every pooled connection (MariaDB
    # max_statement_time / MySQL max_execution_time). A runaway plugin query is
    # killed by the server instead of piling up after the client gave up.
    # 0 disables the cap. Long batch jobs raise it per session.
    DB_STATEMENT_TIMEOUT_SECONDS: int = 60
    # Socket read/write timeout (seconds) of every pooled connection (pymysql
    # read_timeout / write_timeout). Bounds how long a query against a silently
    # dead peer (VIP failover, half-open TCP) blocks before the client gives up
    # and the pool replaces the connection — without it the kernel retransmits
    # for ~16 min (tcp_retries2=15) and every caller, including the cluster
    # heartbeat, waits that long. 0 = auto: DB_STATEMENT_TIMEOUT_SECONDS + 30
    # (at least 90), so a statement that hits the server-side cap is ended by
    # the server, never by the socket. A value <= the statement cap is raised.
    DB_SOCKET_TIMEOUT_SECONDS: int = 0
    # Optional pip wheel cache for plugin requirement installs. Empty (default) =
    # pip's per-instance default. Pointing it at the shared storage speeds up the
    # followers of a cluster, but anyone who can write that directory could poison
    # the next install on every instance — enable only on trusted storage.
    LYNDRIX_PLUGIN_PIP_CACHE_DIR: str = ""
    # Package index for plugin requirement installs (e.g. an internal mirror).
    # Empty = PyPI. pip runs with --isolated and a minimal environment, so
    # PIP_INDEX_URL / pip.conf of the core container are deliberately ignored.
    LYNDRIX_PLUGIN_PIP_INDEX_URL: str = ""
    # Size limits for plugin archives (SC-13). Generous on purpose — the largest
    # first-party plugin is ~15 MB / ~200 files — they only stop a runaway
    # download or a zip bomb from filling memory and the plugin volume.
    LYNDRIX_PLUGIN_MAX_ARCHIVE_MB: int = 200       # downloaded archive
    LYNDRIX_PLUGIN_MAX_EXTRACTED_MB: int = 1024    # sum of the extracted files
    LYNDRIX_PLUGIN_MAX_ARCHIVE_FILES: int = 20000  # entries in the archive
    # Upper bound for an uploaded theme ZIP (tokens/components JSON + images).
    LYNDRIX_THEME_MAX_ZIP_MB: int = 50

    # --- BOOTSTRAP CREDENTIALS ---
    LYNDRIX_ADMIN_USER: str = "admin"
    LYNDRIX_ADMIN_PASSWORD: str = "lyndrix"
    LYNDRIX_ADMIN_EMAIL: str = "admin@lyndrix.local"
    LYNDRIX_BOT_USER: str = "bot"
    LYNDRIX_BOT_PASSWORD: str = "lyndrix-bot"
    # Insecure defaults above are hard-rejected outside dev — see _enforce_secure_defaults().

    # --- VAULT ---
    VAULT_URL: str = "http://vault:8200"
    # Secure by default: Vault TLS verification is enabled. Only disable in dev
    # against a self-signed Vault (non-dev + skip-verify is rejected at startup).
    VAULT_SKIP_VERIFY: bool = False
    LYNDRIX_MASTER_KEY: Optional[str] = None

    # --- CRYPTO & SECURITY ---
    LYNDRIX_ARGON_TIME: int = 3
    LYNDRIX_ARGON_MEM: int = 65536
    LYNDRIX_ARGON_PARALLEL: int = 4

    # --- PLUGIN RECONCILIATION ---
    # Comma-separated list of plugin specs to auto-install on first boot.
    # Format: https://github.com/org/repo[@version]
    LYNDRIX_PLUGINS_DESIRED: Optional[str] = None
    # Whether to auto-update plugins to latest on reboot
    LYNDRIX_PLUGINS_AUTO_UPDATE: bool = False
    # Git URL of the plugin collection/registry used by the marketplace.
    LYNDRIX_PLUGIN_COLLECTION_URL: str = (
        "https://github.com/lyndrix-platform/lyndrix-plugin-collection.git"
    )
    # Interval for the background plugin-update check (seconds; min 300).
    LYNDRIX_PLUGIN_UPDATE_CHECK_INTERVAL_S: int = 21600
    # Comma-separated allowlist of git hostnames the plugin installer may talk
    # to (install/upgrade/version-fetch). Caller-supplied repo URLs (and any
    # PAT configured for a non-GitHub host) are rejected outside this list —
    # the SSRF guard in core.components.plugins.logic.git_providers. Add your
    # self-hosted GitLab's hostname here to install plugins from it.
    LYNDRIX_PLUGIN_REPO_HOSTS: str = "github.com"
    # Seconds a plugin's teardown() may take on disable/unload/reload before
    # the core stops waiting for it and continues (the plugin lifecycle reads
    # this; a hanging teardown must not block the operation forever).
    LYNDRIX_PLUGIN_TEARDOWN_TIMEOUT: float = 15
    # Host the global GitLab token (GITLAB_TOKEN / Vault gitlab_token) belongs to.
    # A token is only ever sent to its own host, over https. Empty = the single
    # non-GitHub host in LYNDRIX_PLUGIN_REPO_HOSTS; with several GitLab hosts on
    # the allowlist this must be set, otherwise the token is not used at all.
    LYNDRIX_PLUGIN_GITLAB_TOKEN_HOST: str = ""

    # --- AUTH PROVIDERS ---
    # Ordered, comma-separated list of providers to try on login: local, ldap, oidc
    # Custom plugin providers must also be listed here to be registered at startup.
    LYNDRIX_AUTH_PROVIDERS: str = "local"

    # --- CORS ---
    # Origins allowed for cross-origin requests (lyndrix-ui dev server and custom frontends).
    CORS_ALLOWED_ORIGINS: List[str] = ["http://localhost:5173", "http://localhost:4321"]

    # --- SYSTEM API KEY ---
    # Master API key for machine-to-machine access to protected HTTP endpoints.
    # Unset by default: when neither this env var nor the Vault-stored
    # `system_api_key` is configured, the API-key auth method is DISABLED entirely
    # (no implicit/empty key is ever accepted). Can also be set via the Settings UI,
    # which persists it to Vault under lyndrix/core/settings → system_api_key.
    # Resolution order: this env var > Vault > disabled.
    LYNDRIX_SYSTEM_API_KEY: Optional[str] = None

    # --- PASSWORD LOGIN ---
    # HTTP Basic (``Authorization: Basic``) against the LOCAL accounts on API
    # routes. On by default so existing automation keeps working; set to false
    # once every client uses an API key or a session token. Basic is throttled
    # like the login form and is never evaluated on the routes that answer
    # without authentication (/api/health, /api/auth/whoami, /api/events).
    LYNDRIX_API_BASIC_AUTH: bool = True
    # Password verifications (Argon2id, 64 MiB each) one process runs at the
    # same time. More of them wait a few seconds for a free slot and are then
    # answered 503 + Retry-After — memory stays bounded under a login flood.
    LYNDRIX_LOGIN_VERIFY_CONCURRENCY: int = 4
    # Absolute lifetime of a login session (the token a web/SSO login returns)
    # in hours; after that the token answers 401 and the user signs in again.
    # 0 = never expires. Named API keys a user creates are NOT affected.
    LYNDRIX_SESSION_MAX_AGE_HOURS: int = 720
    # What the max-age means for LEGACY sessions — those created before this
    # deployment first ran a core that knows the rule (the instant is recorded
    # once in the database, table auth_markers):
    #   exempt            they never expire by age (default: an upgrade signs
    #                     nobody out and breaks no script that uses a session token)
    #   from_enforcement  their age counts from the recorded instant
    #   strict            like any other session (age counts from creation)
    # Revocation, a password change and deleting the account end them regardless.
    LYNDRIX_SESSION_MAX_AGE_LEGACY: str = "exempt"
    # Open event streams (GET /api/events, one per browser tab) a single user
    # may hold on one instance; further ones get 429 and the shell falls back
    # to polling until one closes. Streams without a login are limited per
    # client address at five times this value. 0 = unlimited.
    LYNDRIX_SSE_MAX_CONNECTIONS_PER_USER: int = 20

    # --- LDAP ---
    # Full LDAP URL, e.g. ldap://ldap.example.com:389  or  ldaps://…:636
    LYNDRIX_LDAP_URL: Optional[str] = None
    # Service account used to search the directory
    LYNDRIX_LDAP_BIND_DN: Optional[str] = None
    # Stored in Vault under lyndrix/core/auth → ldap_bind_password (env var as fallback)
    LYNDRIX_LDAP_BIND_PASSWORD: Optional[str] = None
    LYNDRIX_LDAP_BASE_DN: Optional[str] = None
    # LDAP search filter — {username} is replaced with the sanitized input
    LYNDRIX_LDAP_USER_FILTER: str = "(uid={username})"
    # Attribute containing group DNs; use 'memberOf' (AD) or 'memberof' (OpenLDAP)
    LYNDRIX_LDAP_GROUP_ATTR: str = "memberOf"
    # JSON mapping from group DN to list of Lyndrix roles
    # e.g. '{"cn=admins,dc=example,dc=com": ["admin", "superadmin"]}'
    LYNDRIX_LDAP_ROLE_MAPPING: Optional[str] = None
    # Roles assigned to every successfully authenticated LDAP user
    LYNDRIX_LDAP_DEFAULT_ROLES: str = "user"
    LYNDRIX_LDAP_TLS_VERIFY: bool = True

    # --- OIDC / OAuth2 (Authentik, Keycloak, Azure AD, …) ---
    # Issuer URL — for Authentik: https://<host>/application/o/<app-slug>
    LYNDRIX_OIDC_ISSUER: Optional[str] = None
    LYNDRIX_OIDC_CLIENT_ID: Optional[str] = None
    # Stored in Vault under lyndrix/core/auth → oidc_client_secret (env var as fallback)
    LYNDRIX_OIDC_CLIENT_SECRET: Optional[str] = None
    # Must match the redirect URI configured in your OIDC provider
    # e.g. https://lyndrix.example.com/auth/callback/oidc
    LYNDRIX_OIDC_REDIRECT_URI: Optional[str] = None
    LYNDRIX_OIDC_SCOPES: str = "openid profile email"
    # Userinfo claim that contains the list of groups/roles
    LYNDRIX_OIDC_ROLE_CLAIM: str = "groups"
    # Comma-separated group names that grant admin + superadmin roles
    LYNDRIX_OIDC_ADMIN_GROUPS: Optional[str] = None
    # Label shown on the SSO login button, e.g. "Authentik" or "Corporate SSO"
    LYNDRIX_OIDC_DISPLAY_NAME: str = "SSO"

    # --- INTERNATIONALISATION ---
    # BCP-47 language tag used when no user preference is stored.
    DEFAULT_LOCALE: str = "de"
    # Comma-separated list of supported locales.  Only locales in this list
    # are offered in the language switcher.
    SUPPORTED_LOCALES: str = "en,de"

    # --- MESSAGING GATEWAY ---
    # Comma-separated list of provider instances in the format "type:instance_id".
    # Multiple instances of the same type are supported (e.g. two Discord webhooks).
    # Example: "discord:ops,discord:alerts,slack:team"
    # Per-instance config is read from env vars: LYNDRIX_GATEWAY_{TYPE}_{INSTANCE_ID}_{SETTING}
    LYNDRIX_GATEWAY_PROVIDERS: str = ""
    # Maximum seconds to wait for a single adapter.send() call before timing out.
    # Adapters can override this per-class via send_timeout: ClassVar[float].
    LYNDRIX_GATEWAY_SEND_TIMEOUT_SECONDS: float = 30.0
    # Maximum number of retry attempts for a failed dispatch (background retry worker).
    LYNDRIX_GATEWAY_MAX_RETRY_ATTEMPTS: int = 3
    # TTL in seconds for pending correlation actions (interactive button responses).
    LYNDRIX_GATEWAY_CORRELATION_TTL_SECONDS: int = 3600

    # --- UI ENGINE ---
    # Comma-separated list of UI engines to activate alongside the API:
    #   "api"     — pure API only, no UI (default)
    #   "react"   — React SPA served at /app (requires app/ui_dist build)
    #   "nicegui" — NiceGUI admin dashboard at / (optional, session-based)
    # Examples: "react", "nicegui", "react,nicegui"
    # The API always runs regardless of this setting.
    LYNDRIX_UI_ENGINE: str = "api"

    # --- CLUSTER / HIGH AVAILABILITY (opt-in, docs/ha/) ---
    # Deployment topology:
    #   "single"  — one core instance; today's behaviour (default). The cluster
    #               coordinator runs with the "local" driver: this instance is
    #               always the leader, every lease is granted, cluster events
    #               stay local. Plugins use ONE code path for both modes.
    #   "cluster" — N identical instances behind a load balancer sharing one DB
    #               and one Vault. Coordinator "db" (tables cluster_*), leader
    #               lease, bus bridge, preflight, drain on SIGTERM.
    LYNDRIX_CLUSTER_MODE: str = "single"
    # Stable id of this instance (diagnostics, lease holder). Default:
    # "<hostname>-<4 hex>" — a new id after a restart is harmless (leases expire).
    LYNDRIX_INSTANCE_ID: Optional[str] = None
    # Comma-separated roles of this instance: api (serves routes), leader
    # (may hold the core leader lease + singleton plugin leases), runner (hosts
    # pinned:runner plugins, e.g. the IaC orchestrator with the Docker socket).
    # Default: "api,leader,runner" in single mode, "api,leader" in cluster mode.
    LYNDRIX_INSTANCE_ROLES: Optional[str] = None
    # Coordinator driver: local | db. Default: "local" in single, "db" in cluster.
    LYNDRIX_COORDINATOR: Optional[str] = None
    # Lease semantics (seconds): a lease not renewed within TTL is up for grabs;
    # holders renew every HEARTBEAT seconds. Failover time ≈ TTL.
    LYNDRIX_LEASE_TTL_SECONDS: int = 30
    LYNDRIX_LEASE_HEARTBEAT_SECONDS: int = 10
    # Driver "db": poll interval of the cluster_events table (milliseconds).
    LYNDRIX_EVENT_POLL_MS: int = 500
    # Reverse proxies whose X-Forwarded-* headers are trusted (uvicorn
    # --forwarded-allow-ips, exported by docker/entrypoint.sh). Mandatory behind
    # any load balancer, otherwise the login limiter keys on the LB's IP.
    LYNDRIX_TRUSTED_PROXIES: str = "127.0.0.1"
    # SIGTERM handling: /api/ready answers 503 for this many seconds (the LB
    # takes the instance out), then SSE streams are closed with a reconnect
    # hint, leases are released and the process exits. Default: 0 in single
    # mode (today's behaviour), 10 in cluster mode.
    LYNDRIX_DRAIN_SECONDS: Optional[int] = None
    # How long an instance that stopped gracefully (tombstone) or went silent
    # while draining counts as "restarting" for its peers before it is "dead":
    # ctx.has_live_role() stays true and pinned plugins answer a short
    # Retry-After meanwhile. Should cover a container restart (image pull
    # excluded); rows are pruned after grace + TTL at the earliest.
    LYNDRIX_RESTART_GRACE_SECONDS: int = 90
    # Rolling restart (POST /api/system/restart in cluster mode): how long the
    # leader waits for ONE restarted instance to be back and ready before it
    # aborts the run instead of restarting the next one.
    LYNDRIX_RESTART_INSTANCE_TIMEOUT_SECONDS: int = 300
    # Roles whose instances must see ONE shared STORAGE_DIR (comma list): they
    # serve user files (uploads, attachments, themes). The preflight "storage"
    # check compares only these instances; a runner-only instance on another
    # host is reported for information, not as a problem. Empty = nobody.
    LYNDRIX_STORAGE_SHARED_ROLES: str = "api"
    # Cluster mode: the preflight re-checks the cluster contracts this often
    # (seconds, at least 30). A check that could not decide gets up to five
    # quick re-runs (every two heartbeats) first, then this interval applies.
    LYNDRIX_PREFLIGHT_INTERVAL_SECONDS: int = 300
    # Whether a Vault outage AFTER the boot fails /api/ready. Default false:
    # the outage is reported (/api/ready "degraded", /api/health status
    # "degraded", preflight check "vault", log) but the instance stays in
    # rotation — logins, sessions and everything database-backed keep working,
    # only secrets/settings stored in Vault are unavailable until it returns.
    # With one Vault behind several cores, true turns a Vault restart into 503
    # on every instance at once; set it only when Vault itself is highly
    # available and an instance without Vault must not serve. During boot
    # (Vault never opened) /api/ready is 503 either way.
    LYNDRIX_READY_REQUIRES_VAULT: bool = False
    # Cluster mode: /api/ready stays 503 ("plugins:converging") after boot until
    # the plugins recorded in plugin_states are installed and activated on this
    # instance — a fresh pod with an empty plugin directory would otherwise take
    # traffic and answer 404 for every plugin route while it still downloads
    # them. After this many seconds the instance turns ready anyway (a broken
    # plugin repo must not keep it out forever); 0 = do not wait.
    # 300 s stays well inside the Kubernetes default progressDeadlineSeconds
    # (600): a pod whose plugin repo is unreachable turns ready (preflight
    # "plugins: warn") instead of failing the whole rollout at the same moment.
    LYNDRIX_READY_PLUGIN_WAIT_SECONDS: int = 300
    # Central log (cluster_logs): every instance ships its log lines (>= LEVEL,
    # minus EXCLUDE — comma list, trailing * = prefix) to the shared table so the
    # UI shows any instance's log from any instance; the leader keeps
    # RETENTION_HOURS and at most MAX_PER_INSTANCE lines per instance.
    LYNDRIX_LOG_DB_ENABLED: bool = True
    LYNDRIX_LOG_DB_LEVEL: str = "INFO"
    LYNDRIX_LOG_DB_EXCLUDE: str = "uvicorn.access"
    LYNDRIX_LOG_DB_RETENTION_HOURS: int = 24
    LYNDRIX_LOG_DB_MAX_PER_INSTANCE: int = 5000
    # Recycle pooled DB connections after this many seconds (proxies such as
    # MaxScale drop idle connections; 0 = never).
    DB_POOL_RECYCLE_SECONDS: int = 300
    # Set to 1 to silence the preflight warning when DB_HOST is a Galera node
    # addressed directly instead of through MaxScale/ProxySQL.
    DB_ALLOW_DIRECT_NODE: bool = False
    # Comma-separated list of every Vault node (https://v1:8200,…). Today used
    # by the preflight health check; the leader-driven multi-node unseal is a
    # later milestone (docs/ha/building-blocks/secrets.md).
    VAULT_NODES: Optional[str] = None

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore"
    )

    @property
    def DATABASE_URL(self) -> str:
        return f"mysql+pymysql://{self.DB_USER}:{self.DB_PASSWORD}@{self.DB_HOST}/{self.DB_NAME}"

    @property
    def DATABASE_URL_SAFE(self) -> str:
        """Connection string with credentials redacted for logging."""
        return f"mysql+pymysql://{self.DB_USER}:***@{self.DB_HOST}/{self.DB_NAME}"

    @property
    def LYNDRIX_VAULT_KEY_FILE(self) -> str:
        return f"{self.SECURITY_DIR}/vault_keys.enc"

    @property
    def desired_plugins(self) -> List[str]:
        """Parses LYNDRIX_PLUGINS_DESIRED into a list of plugin URLs."""
        return [plugin["url"] for plugin in self.desired_plugin_specs]

    @property
    def desired_plugin_specs(self) -> List[Dict[str, str]]:
        """Parses desired plugin specs into url/version pairs."""
        if not self.LYNDRIX_PLUGINS_DESIRED:
            return []

        specs = []
        for raw_entry in self.LYNDRIX_PLUGINS_DESIRED.split(","):
            entry = raw_entry.strip()
            if not entry:
                continue

            url = entry
            version = "latest"
            match = re.match(r"^(https?://[^@]+?)(?:@([^/@]+))?$", entry)
            if match:
                url = match.group(1)
                if match.group(2):
                    version = match.group(2)

            specs.append({"url": url, "version": version})

        return specs

    @property
    def gateway_provider_specs(self) -> List[Dict[str, str]]:
        """Parse LYNDRIX_GATEWAY_PROVIDERS into structured provider configs.

        Each entry contains::

            {"type": "discord", "instance_id": "ops",
             "env_prefix": "LYNDRIX_GATEWAY_DISCORD_OPS"}

        Returns an empty list when LYNDRIX_GATEWAY_PROVIDERS is unset.
        """
        if not self.LYNDRIX_GATEWAY_PROVIDERS:
            return []
        specs: List[Dict[str, str]] = []
        for raw in self.LYNDRIX_GATEWAY_PROVIDERS.split(","):
            entry = raw.strip()
            if not entry:
                continue
            if ":" not in entry:
                import logging as _logging
                _logging.getLogger("Core:Config").warning(
                    "LYNDRIX_GATEWAY_PROVIDERS: ignoring malformed entry '%s' "
                    "(expected format 'type:instance_id', e.g. 'discord:ops')",
                    entry,
                )
                continue
            ptype, _, instance_id = entry.partition(":")
            ptype       = ptype.strip()
            instance_id = instance_id.strip()
            prefix = (
                f"LYNDRIX_GATEWAY_{ptype.upper()}_"
                f"{instance_id.upper().replace('-', '_').replace(' ', '_')}"
            )
            specs.append({"type": ptype, "instance_id": instance_id, "env_prefix": prefix})
        return specs

    def get_gateway_provider_setting(self, env_prefix: str, key: str) -> Optional[str]:
        """Return the env var value for a per-instance provider setting.

        Looks up ``{env_prefix}_{key.upper()}`` from the OS environment.
        Returns ``None`` when the variable is not set; callers should fall back
        to Vault via ``ctx.get_secret()`` in that case.

        Example::

            # LYNDRIX_GATEWAY_DISCORD_OPS_WEBHOOK_URL=https://…
            val = settings.get_gateway_provider_setting(
                "LYNDRIX_GATEWAY_DISCORD_OPS", "WEBHOOK_URL"
            )
        """
        full_key = f"{env_prefix}_{key.upper().replace('-', '_')}"
        return os.getenv(full_key)

    def _insecure_default_violations(self) -> List[str]:
        """List the production-unsafe defaults that are currently active."""
        violations = [
            name
            for name, dev_default in _INSECURE_DEFAULTS.items()
            if getattr(self, name) == dev_default
        ]
        if self.VAULT_SKIP_VERIFY:
            violations.append("VAULT_SKIP_VERIFY (Vault TLS verification disabled)")
        return violations

    @field_validator("HOME_ROUTE", mode="before")
    @classmethod
    def _home_route_or_default(cls, value: Any) -> str:
        """On load (env, .env, defaults) an invalid value falls back to /dashboard.

        Writes are rejected earlier, by ``EditableSetting.validated``.
        """
        try:
            return validate_home_route(value)
        except ValueError:
            _config_log.warning("CONFIG: invalid HOME_ROUTE %r — using %s.", value, DEFAULT_HOME_ROUTE)
            return DEFAULT_HOME_ROUTE

    @model_validator(mode="after")
    def _validate_session_policy(self) -> "Settings":
        mode = (self.LYNDRIX_SESSION_MAX_AGE_LEGACY or "exempt").strip().lower()
        if mode not in ("exempt", "from_enforcement", "strict"):
            raise ValueError(
                "LYNDRIX_SESSION_MAX_AGE_LEGACY must be 'exempt', 'from_enforcement' or 'strict', "
                f"got {self.LYNDRIX_SESSION_MAX_AGE_LEGACY!r}"
            )
        self.LYNDRIX_SESSION_MAX_AGE_LEGACY = mode
        return self

    @model_validator(mode="after")
    def _validate_cluster_mode(self) -> "Settings":
        mode = (self.LYNDRIX_CLUSTER_MODE or "single").strip().lower()
        if mode not in ("single", "cluster"):
            raise ValueError(
                f"LYNDRIX_CLUSTER_MODE must be 'single' or 'cluster', got {self.LYNDRIX_CLUSTER_MODE!r}"
            )
        self.LYNDRIX_CLUSTER_MODE = mode

        driver = (self.LYNDRIX_COORDINATOR or ("db" if mode == "cluster" else "local")).strip().lower()
        if driver not in ("local", "db"):
            raise ValueError(f"LYNDRIX_COORDINATOR must be 'local' or 'db', got {self.LYNDRIX_COORDINATOR!r}")
        if mode == "cluster" and driver == "local":
            raise ValueError(
                "LYNDRIX_CLUSTER_MODE=cluster needs a shared coordinator — set LYNDRIX_COORDINATOR=db "
                "(the 'local' driver cannot elect a leader across instances)"
            )
        self.LYNDRIX_COORDINATOR = driver

        roles_raw = self.LYNDRIX_INSTANCE_ROLES or ("api,leader" if mode == "cluster" else "api,leader,runner")
        roles = [r.strip().lower() for r in roles_raw.split(",") if r.strip()]
        unknown = sorted(set(roles) - {"api", "leader", "runner"})
        if unknown:
            raise ValueError(
                f"LYNDRIX_INSTANCE_ROLES contains unknown role(s) {unknown}; allowed: api, leader, runner"
            )
        if not roles:
            raise ValueError("LYNDRIX_INSTANCE_ROLES must name at least one role (api, leader, runner)")
        self.LYNDRIX_INSTANCE_ROLES = ",".join(dict.fromkeys(roles))

        if self.LYNDRIX_LEASE_TTL_SECONDS < 5 or self.LYNDRIX_LEASE_HEARTBEAT_SECONDS < 1:
            raise ValueError("LYNDRIX_LEASE_TTL_SECONDS must be >= 5 and LYNDRIX_LEASE_HEARTBEAT_SECONDS >= 1")
        if self.LYNDRIX_LEASE_HEARTBEAT_SECONDS * 2 > self.LYNDRIX_LEASE_TTL_SECONDS:
            raise ValueError(
                "LYNDRIX_LEASE_HEARTBEAT_SECONDS must be at most half of LYNDRIX_LEASE_TTL_SECONDS "
                "(a holder needs at least two renewal chances before its lease expires)"
            )
        if self.LYNDRIX_EVENT_POLL_MS < 100:
            raise ValueError("LYNDRIX_EVENT_POLL_MS must be >= 100")
        if self.LYNDRIX_DRAIN_SECONDS is None:
            self.LYNDRIX_DRAIN_SECONDS = 10 if mode == "cluster" else 0
        elif self.LYNDRIX_DRAIN_SECONDS < 0:
            raise ValueError("LYNDRIX_DRAIN_SECONDS must be >= 0")
        if self.LYNDRIX_RESTART_GRACE_SECONDS < 0:
            raise ValueError("LYNDRIX_RESTART_GRACE_SECONDS must be >= 0")
        if self.LYNDRIX_READY_PLUGIN_WAIT_SECONDS < 0:
            raise ValueError("LYNDRIX_READY_PLUGIN_WAIT_SECONDS must be >= 0")
        return self

    # ------------------------------------------------------------------
    # Cluster helpers
    # ------------------------------------------------------------------

    @property
    def is_cluster(self) -> bool:
        return self.LYNDRIX_CLUSTER_MODE == "cluster"

    @property
    def instance_roles(self) -> List[str]:
        return [r for r in (self.LYNDRIX_INSTANCE_ROLES or "").split(",") if r]

    @property
    def vault_nodes(self) -> List[str]:
        """Every Vault node URL from VAULT_NODES, falling back to VAULT_URL."""
        raw = (self.VAULT_NODES or "").strip()
        nodes = [n.strip().rstrip("/") for n in raw.split(",") if n.strip()]
        return nodes or [self.VAULT_URL.rstrip("/")]

    @model_validator(mode="after")
    def _enforce_secure_defaults(self) -> "Settings":
        """Fail fast in non-dev when production-unsafe defaults are still active.

        In dev these are only logged as warnings; in any other environment the
        application refuses to start so a misconfigured prod instance never boots
        with default credentials, a guessable session secret, or Vault TLS off.
        """
        if self.ENV_TYPE == "dev":
            self.warn_insecure_defaults()
            return self
        violations = self._insecure_default_violations()
        if violations:
            bullet_list = "".join(f"\n    {v}" for v in violations)
            raise ValueError(
                f"Insecure development defaults detected (ENV_TYPE={self.ENV_TYPE!r}).\n"
                f"Set these environment variables to secure values before deploying:{bullet_list}"
            )
        return self

    def warn_insecure_defaults(self) -> None:
        """Emit a log warning for every production-unsafe default in use."""
        for violation in self._insecure_default_violations():
            _config_log.warning(
                "SECURITY: insecure development default active — %s. "
                "Set a secure value for production.",
                violation,
            )

    # ------------------------------------------------------------------
    # Auth provider helpers
    # ------------------------------------------------------------------

    @property
    def active_auth_providers(self) -> List[str]:
        """Ordered list of provider IDs derived from LYNDRIX_AUTH_PROVIDERS."""
        return [p.strip() for p in self.LYNDRIX_AUTH_PROVIDERS.split(",") if p.strip()]

    @property
    def ldap_role_mapping(self) -> Dict[str, List[str]]:
        """Parse LYNDRIX_LDAP_ROLE_MAPPING JSON into a dict."""
        if not self.LYNDRIX_LDAP_ROLE_MAPPING:
            return {}
        try:
            import json
            return json.loads(self.LYNDRIX_LDAP_ROLE_MAPPING)
        except (json.JSONDecodeError, TypeError):
            _config_log.warning("CONFIG: LYNDRIX_LDAP_ROLE_MAPPING is not valid JSON — ignored.")
            return {}

    @property
    def ldap_default_roles(self) -> List[str]:
        return [r.strip() for r in self.LYNDRIX_LDAP_DEFAULT_ROLES.split(",") if r.strip()]

    @property
    def oidc_admin_groups(self) -> List[str]:
        if not self.LYNDRIX_OIDC_ADMIN_GROUPS:
            return []
        return [g.strip() for g in self.LYNDRIX_OIDC_ADMIN_GROUPS.split(",") if g.strip()]

    def is_env_locked(self, field: str) -> bool:
        """True when ``field`` is provided by the OS environment or the ``.env`` file.

        Such a value is the operator's deployment configuration and outranks
        anything saved through the UI (documented order: OS env > .env > Vault >
        default). The UI shows the field as locked and Vault hydration skips it.
        """
        return os.getenv(field) is not None or field in _dotenv_fields()

    def hydrate_from_vault(self) -> int:
        """
        Apply Vault-stored values (lyndrix/core/settings) onto editable fields.

        Environment variables and ``.env`` entries always win: a field provided
        by either is never overridden here.  This is what makes UI-saved
        settings survive a reboot while keeping the deployment authoritative.

        Every value is validated like a UI save (field type, select options,
        model validators). An invalid stored value is skipped with a warning —
        it never reaches the live settings and never fails the boot.

        Returns the number of fields that were applied.
        """
        try:
            from core.services import vault_instance
        except ImportError:
            return 0
        if not getattr(vault_instance, "is_connected", False):
            return 0
        try:
            resp = vault_instance.client.secrets.kv.v2.read_secret_version(
                path="core/settings", mount_point="lyndrix"
            )
            data = resp["data"]["data"] or {}
        except Exception as exc:
            _config_log.warning("CONFIG: Could not read settings from Vault — skipped: %s", exc)
            return 0

        candidates: Dict[str, Any] = {}
        for spec in EDITABLE_SETTINGS:
            if spec.field not in data:
                continue
            if self.is_env_locked(spec.field):
                continue  # env / .env takes precedence — never override
            try:
                candidates[spec.field] = spec.validated(data[spec.field])
            except (ValueError, TypeError) as exc:
                _config_log.warning(
                    f"CONFIG: Ignoring invalid Vault value for '{spec.field}': {exc}"
                )

        validated = self._validate_candidates(candidates)
        for field_name in candidates:
            setattr(self, field_name, getattr(validated, field_name))
        if candidates:
            _config_log.info(f"CONFIG: Hydrated {len(candidates)} setting(s) from Vault.")
        return len(candidates)

    def _validate_candidates(self, candidates: Dict[str, Any]) -> "Settings":
        """Validate ``candidates`` on top of the current values through the model.

        Fields pydantic rejects are dropped from ``candidates`` (in place) with a
        warning; when a model-level rule fails (no single field to blame) all of
        them are dropped. Returns the validated model for the remaining ones.
        """
        while candidates:
            try:
                return type(self).model_validate({**self.model_dump(), **candidates})
            except ValidationError as exc:
                bad = {str(err["loc"][0]) for err in exc.errors() if err.get("loc")} & set(candidates)
                if not bad:
                    _config_log.warning(
                        "CONFIG: Vault settings rejected as a whole (%s) — keeping current values.",
                        "; ".join(err.get("msg", "") for err in exc.errors()),
                    )
                    bad = set(candidates)
                for field_name in bad:
                    _config_log.warning(
                        f"CONFIG: Ignoring invalid Vault value for '{field_name}' — keeping the current one."
                    )
                    candidates.pop(field_name, None)
        return self

    def get(self, env_var: str, vault_key: Optional[str] = None, default: Optional[str] = None) -> Optional[str]:
        """
        Cloud-Native Configuration Hierarchy (ENV First):
        1. OS Environment Variable
        2. .env File (via Pydantic)
        3. Vault KV (If connected)
        4. Default Value
        """
        # 1. Strict OS Environment check
        val = os.getenv(env_var)
        if val is not None:
            return val

        # 2. Pydantic config (falls back to .env automatically)
        if hasattr(self, env_var):
            val = getattr(self, env_var)
            if val is not None:
                return val

        # 3. Secure Vault integration (Lazy import to avoid circular dependency)
        if vault_key:
            try:
                from core.services import vault_instance
                if vault_instance.is_connected:
                    secret = vault_instance.client.secrets.kv.v2.read_secret_version(path="core/settings", mount_point="lyndrix")
                    if secret and 'data' in secret and 'data' in secret['data']:
                        v_val = secret['data']['data'].get(vault_key)
                        if v_val is not None:
                            return v_val
            except Exception as exc:
                _config_log.warning("CONFIG: Vault lookup for '%s' failed: %s", vault_key, exc)

        # 4. Fallback
        if default is None:
            _config_log.warning(f"CONFIG: No value found for '{env_var}' and no default provided.")
        return default


# Singleton for the entire application
try:
    settings = Settings()
except ValidationError as _exc:
    _lines = ["", "=" * 68, "FATAL: Lyndrix refused to start — configuration error", "=" * 68]
    for _err in _exc.errors():
        _msg = _err.get("msg", "")
        _msg = _msg.removeprefix("Value error, ")
        _lines.append(_msg)
    _lines.append("=" * 68)
    print("\n".join(_lines), file=sys.stderr)
    sys.exit(1)


_DOTENV_FIELDS: Optional[frozenset] = None


def _dotenv_fields() -> frozenset:
    """Names of the settings provided by the ``.env`` file (read once).

    pydantic-settings loads ``.env`` at startup only, so the set is fixed for
    the process lifetime. Matching is case-insensitive like pydantic-settings.
    """
    global _DOTENV_FIELDS
    if _DOTENV_FIELDS is None:
        fields: set = set()
        env_file = Settings.model_config.get("env_file")
        try:
            from dotenv import dotenv_values

            if env_file and os.path.isfile(env_file):
                present = {str(k).upper() for k, v in dotenv_values(env_file).items() if v is not None}
                fields = {name for name in Settings.model_fields if name.upper() in present}
        except Exception as exc:  # pragma: no cover - defensive: never fail startup over this
            _config_log.warning("CONFIG: could not inspect %s for locked settings: %s", env_file, exc)
        _DOTENV_FIELDS = frozenset(fields)
    return _DOTENV_FIELDS


# ──────────────────────────────────────────────────────────────────────────────
# Editable settings registry (System tab in the Settings UI)
#
# These are the runtime-relevant application settings that may be changed from
# the dashboard.  Each entry's `field` is BOTH the Settings attribute and the OS
# environment variable name (pydantic-settings reads env vars matching the field
# name).  Values saved from the UI are persisted to Vault (lyndrix/core/settings)
# and re-applied on boot via Settings.hydrate_from_vault(), unless the matching
# environment variable or .env entry is set — in which case that always wins
# (Settings.is_env_locked).
# ──────────────────────────────────────────────────────────────────────────────

@dataclass
class EditableSetting:
    field: str                 # Settings attribute == OS env var name
    label: str                 # human-friendly label
    description: str           # shown in the UI (env var key is appended automatically)
    kind: str = "str"          # "str" | "bool" | "int" | "select"
    options: List[str] = dataclass_field(default_factory=list)  # for kind == "select"
    category: str = "Application"
    sensitive: bool = False
    # Extra rule for the coerced value; raises ``ValueError`` to reject it.
    check: Optional[Callable[[Any], Any]] = None

    @property
    def env_var(self) -> str:
        return self.field

    def validated(self, raw: Any) -> Any:
        """``coerce`` plus the checks a stored value must pass before it is applied.

        Raises ``ValueError`` for a select value outside ``options`` or a value
        that cannot be converted (e.g. a non-numeric int).
        """
        value = self.coerce(raw)
        if self.kind == "select" and self.options and value not in self.options:
            raise ValueError(f"{value!r} is not one of {self.options}")
        if self.check:
            self.check(value)
        return value

    def coerce(self, raw: Any) -> Any:
        """Convert a raw (UI / Vault) value into the proper Python type."""
        if self.kind == "bool":
            if isinstance(raw, bool):
                return raw
            return str(raw).strip().lower() in ("1", "true", "yes", "on")
        if self.kind == "int":
            return int(raw)
        return "" if raw is None else str(raw)


EDITABLE_SETTINGS: List[EditableSetting] = [
    # ── Application ──────────────────────────────────────────────────────────
    EditableSetting("APP_NAME", "Application Name",
                    "Internal application name used across the platform.",
                    category="Application"),
    EditableSetting("APP_TITLE", "Application Title",
                    "Title shown in the browser tab and UI header.",
                    category="Application"),
    EditableSetting("LOG_LEVEL", "Log Level",
                    "Root logging verbosity. Applied immediately on save.",
                    kind="select",
                    options=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
                    category="Application"),
    EditableSetting("LYNDRIX_UI_ENGINE", "UI Engine",
                    "Which UI engine core serves. 'react'/'both' require the built "
                    "React bundle (app/ui_dist). Takes effect on restart.",
                    kind="select",
                    options=["nicegui", "react", "both"],
                    category="Application"),
    # ── Localization ─────────────────────────────────────────────────────────
    EditableSetting("DEFAULT_LOCALE", "Default Locale",
                    "BCP-47 language tag used when a user has no preference (e.g. en, de).",
                    category="Localization"),
    EditableSetting("SUPPORTED_LOCALES", "Supported Locales",
                    "Comma-separated list of locales offered in the language switcher.",
                    category="Localization"),
    # ── Theming ──────────────────────────────────────────────────────────────
    EditableSetting("THEME_ENGINE_ENABLED", "Theme Engine Enabled",
                    "Enable the dynamic theme engine.",
                    kind="bool", category="Theming"),
    EditableSetting("THEME_DB_OVERRIDES_ENABLED", "Theme DB Overrides Enabled",
                    "Allow theme overrides stored in the database to take effect.",
                    kind="bool", category="Theming"),
    EditableSetting("DEFAULT_THEME_ID", "Default Theme ID",
                    "Identifier of the theme applied by default.",
                    category="Theming"),
    EditableSetting("HOME_ROUTE", "Home Route",
                    "In-app path of the start page, e.g. /dashboard or a plugin page "
                    "(/apps/<plugin>/<route>). Users can override it in their preferences.",
                    category="Application", check=validate_home_route),
    # ── Plugins ──────────────────────────────────────────────────────────────
    EditableSetting("LYNDRIX_PLUGINS_DESIRED", "Desired Plugins",
                    "Comma-separated plugin specs to reconcile on boot: "
                    "https://github.com/org/repo[@version].",
                    category="Plugins"),
    EditableSetting("LYNDRIX_PLUGINS_AUTO_UPDATE", "Auto-Update Plugins On Boot",
                    "Automatically update installed plugins to the latest version on reboot.",
                    kind="bool", category="Plugins"),
    EditableSetting("LYNDRIX_PLUGIN_COLLECTION_URL", "Plugin Collection URL",
                    "Git URL of the plugin collection/registry used by the marketplace.",
                    category="Plugins"),
    EditableSetting("LYNDRIX_PLUGIN_UPDATE_CHECK_INTERVAL_S", "Update Check Interval (s)",
                    "How often the background job checks installed plugins for newer "
                    "release tags (seconds, minimum 300).",
                    kind="int", category="Plugins"),
    EditableSetting("LYNDRIX_PLUGIN_REPO_HOSTS", "Allowed Plugin Repo Hosts",
                    "Comma-separated git hostnames the plugin installer may fetch "
                    "from (install/upgrade/version-fetch). Add a self-hosted GitLab "
                    "hostname here to install plugins from it.",
                    category="Plugins"),
]

EDITABLE_SETTING_CATEGORIES: List[str] = ["Application", "Localization", "Theming", "Plugins"]
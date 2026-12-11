from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from config import settings
from core.safe_paths import resolve_within
from core.theming.loader import _THEME_ID_RE, load_theme_pack
from core.theming.models import ThemePack
from core.theming.schema import (
    TOKEN_VALUE_VALIDATORS,
    is_safe_asset_filename,
    is_safe_css_value,
    is_valid_css_color,
    is_valid_css_var_name,
)

log = logging.getLogger("Core:ThemeEngine")

THEMES_BASE_DIR = Path(__file__).resolve().parents[2] / "assets" / "themes"


def user_themes_dir() -> Path:
    """Where uploaded themes live: ``STORAGE_DIR/themes``.

    The built-in themes ship inside the image (``THEMES_BASE_DIR``); uploads
    must survive an image update and be visible to every instance of a
    cluster, so they go to the shared storage directory instead.
    """
    return Path(settings.STORAGE_DIR) / "themes"


# --- Theming v2 Phase-1 token categories -----------------------------------
# Exact defaults from the token contract — chosen to reproduce today's
# hardcoded look, so a pack that omits a category (or a key within one)
# falls back to these values with zero visual change. Each category is a
# flat ``key -> CSS value`` map (no light/dark split; the mode split lives
# only in ``colors``). ``(defaults, var_names)`` pairs share keys so the
# resolver below can zip them generically.

_RADIUS_DEFAULTS: dict[str, str] = {
    "sm": "0.125rem",
    "DEFAULT": "0.25rem",
    "md": "0.375rem",
    "lg": "0.5rem",
    "xl": "0.75rem",
    "2xl": "1rem",
    "3xl": "1.5rem",
    "full": "9999px",
}
_RADIUS_VARS: dict[str, str] = {
    "sm": "--lx-radius-sm",
    "DEFAULT": "--lx-radius",
    "md": "--lx-radius-md",
    "lg": "--lx-radius-lg",
    "xl": "--lx-radius-xl",
    "2xl": "--lx-radius-2xl",
    "3xl": "--lx-radius-3xl",
    "full": "--lx-radius-full",
}

_SPACING_DEFAULTS: dict[str, str] = {"unit": "0.25rem"}
_SPACING_VARS: dict[str, str] = {"unit": "--lx-space-unit"}

_TYPOGRAPHY_DEFAULTS: dict[str, str] = {
    "font_sans": '"Inter", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
    "font_mono": '"JetBrains Mono", "Fira Code", ui-monospace, SFMono-Regular, monospace',
    "text_scale": "1",
    # Micro-typography (eyebrow / meta labels), scaled by --lx-text-scale so
    # they track the global density knob like the Tailwind fontSize scale does.
    "text_2xs": "calc(0.6875rem * var(--lx-text-scale))",
    "text_3xs": "calc(0.625rem * var(--lx-text-scale))",
}
_TYPOGRAPHY_VARS: dict[str, str] = {
    "font_sans": "--lx-font-sans",
    "font_mono": "--lx-font-mono",
    "text_scale": "--lx-text-scale",
    "text_2xs": "--lx-text-2xs",
    "text_3xs": "--lx-text-3xs",
}

_SHADOW_DEFAULTS: dict[str, str] = {
    "sm": "0 1px 2px 0 rgb(0 0 0 / 0.25)",
    "md": "0 8px 24px -12px rgb(0 0 0 / 0.45)",
    "lg": "0 30px 80px -20px rgb(0 0 0 / 0.6)",
    "glow": "0 0 30px rgb(0 212 255 / 0.3)",
}
_SHADOW_VARS: dict[str, str] = {
    "sm": "--lx-shadow-sm",
    "md": "--lx-shadow-md",
    "lg": "--lx-shadow-lg",
    "glow": "--lx-shadow-glow",
}

_BLUR_DEFAULTS: dict[str, str] = {"xs": "10px", "sm": "8px", "md": "16px", "lg": "24px"}
_BLUR_VARS: dict[str, str] = {
    "xs": "--lx-blur-xs", "sm": "--lx-blur-sm", "md": "--lx-blur-md", "lg": "--lx-blur-lg",
}

_TRANSITION_DEFAULTS: dict[str, str] = {
    "fast": "150ms",
    "base": "250ms",
    "slow": "400ms",
    "ease": "cubic-bezier(0.4, 0, 0.2, 1)",
}
_TRANSITION_VARS: dict[str, str] = {
    "fast": "--lx-transition-fast",
    "base": "--lx-transition-base",
    "slow": "--lx-transition-slow",
    "ease": "--lx-ease",
}

_GRADIENT_DEFAULTS: dict[str, str] = {
    "accent": "linear-gradient(135deg, var(--lx-accent), var(--lx-accent-2), var(--lx-accent-3))",
    # Semantic header-stripe family (the `.lx-card-accent[--variant]` motif).
    # Built from the state/accent/chart tokens so they re-skin with the theme.
    "success": "linear-gradient(90deg, var(--lx-state-success), var(--lx-chart-8))",
    "warning": "linear-gradient(90deg, var(--lx-warning), var(--lx-chart-4))",
    "info": "linear-gradient(90deg, var(--lx-accent-2), var(--lx-accent))",
    "danger": "linear-gradient(90deg, var(--lx-state-down), var(--lx-chart-5))",
}
_GRADIENT_VARS: dict[str, str] = {
    "accent": "--lx-gradient-accent",
    "success": "--lx-gradient-success",
    "warning": "--lx-gradient-warning",
    "info": "--lx-gradient-info",
    "danger": "--lx-gradient-danger",
}

_BORDER_DEFAULTS: dict[str, str] = {"width": "1px", "rail": "3px"}
_BORDER_VARS: dict[str, str] = {"width": "--lx-border-width", "rail": "--lx-rail-width"}

# Icon-size scale (material-icons font-size / svg box). Mode-invariant.
_ICON_DEFAULTS: dict[str, str] = {"xs": "14px", "sm": "16px", "md": "18px", "lg": "32px"}
_ICON_VARS: dict[str, str] = {
    "xs": "--lx-icon-xs", "sm": "--lx-icon-sm", "md": "--lx-icon-md", "lg": "--lx-icon-lg",
}

# Stacking-context scale for floating layers.
_ZINDEX_DEFAULTS: dict[str, str] = {"dropdown": "1000", "modal": "1100", "toast": "1200"}
_ZINDEX_VARS: dict[str, str] = {
    "dropdown": "--lx-z-dropdown", "modal": "--lx-z-modal", "toast": "--lx-z-toast",
}

# Misc effect scalars: promoted glass-saturate magic number + badge tint opacities.
_EFFECT_DEFAULTS: dict[str, str] = {
    "glass_saturate": "160%",
    "badge_bg_opacity": "0.15",
    "badge_border_opacity": "0.30",
}
_EFFECT_VARS: dict[str, str] = {
    "glass_saturate": "--lx-glass-saturate",
    "badge_bg_opacity": "--lx-badge-bg-opacity",
    "badge_border_opacity": "--lx-badge-border-opacity",
}

# (category name, defaults, var names) — iterated by _resolve_token_category.
_TOKEN_CATEGORIES: tuple[tuple[str, dict[str, str], dict[str, str]], ...] = (
    ("radius", _RADIUS_DEFAULTS, _RADIUS_VARS),
    ("spacing", _SPACING_DEFAULTS, _SPACING_VARS),
    ("typography", _TYPOGRAPHY_DEFAULTS, _TYPOGRAPHY_VARS),
    ("shadow", _SHADOW_DEFAULTS, _SHADOW_VARS),
    ("blur", _BLUR_DEFAULTS, _BLUR_VARS),
    ("transition", _TRANSITION_DEFAULTS, _TRANSITION_VARS),
    ("gradient", _GRADIENT_DEFAULTS, _GRADIENT_VARS),
    ("border", _BORDER_DEFAULTS, _BORDER_VARS),
    ("icon", _ICON_DEFAULTS, _ICON_VARS),
    ("zindex", _ZINDEX_DEFAULTS, _ZINDEX_VARS),
    ("effect", _EFFECT_DEFAULTS, _EFFECT_VARS),
)


def _safe_color(item: Any, dark: bool) -> str | None:
    """The mode's colour of a token, or None when unset or not a literal colour.

    Packs uploaded before the strict upload validation may still hold arbitrary
    strings; callers fall back to the built-in default for those (SC-02).
    """
    if not item:
        return None
    value = item.dark if dark else item.light
    return value.strip() if is_valid_css_color(value) else None


class ThemeEngine:
    def __init__(self, base_dir: Path | None = None, user_dir: Path | None = None):
        self.base_dir = base_dir or THEMES_BASE_DIR          # built-in (read-only image)
        self.user_dir = user_dir if user_dir is not None else user_themes_dir()  # uploads (shared storage)
        # plugin_id → {STYLE_KEY: "tailwind classes", ...}
        self._plugin_overrides: dict[str, dict[str, str]] = {}

    def theme_dir(self, theme_id: str) -> Path:
        """Directory of ``theme_id``: an uploaded theme (shared storage) wins
        over a built-in one of the same id; unknown ids resolve to the built-in
        path so callers get a consistent "not found" there. Raises ``ValueError``
        for anything but a single safe path component (``[A-Za-z0-9_-]+``) —
        ids come straight from URLs and file names."""
        if not _THEME_ID_RE.match(theme_id or ""):
            raise ValueError(f"Invalid theme_id: {theme_id!r}")
        candidate = resolve_within(self.user_dir, theme_id)
        if (candidate / "tokens.json").exists():
            return candidate
        return resolve_within(self.base_dir, theme_id)

    def theme_exists(self, theme_id: str) -> bool:
        try:
            return (self.theme_dir(theme_id) / "tokens.json").exists()
        except ValueError:
            return False

    def resolve_theme(self, theme_id: str | None = None) -> ThemePack:
        active_id = theme_id or settings.DEFAULT_THEME_ID
        try:
            return load_theme_pack(self.theme_dir(active_id).parent, active_id)
        except Exception:
            return load_theme_pack(self.theme_dir(settings.DEFAULT_THEME_ID).parent, settings.DEFAULT_THEME_ID)

    def resolve_color(self, key: str, dark: bool, theme_id: str | None = None) -> str | None:
        theme = self.resolve_theme(theme_id)
        return _safe_color(theme.tokens.colors.get(key), dark)

    def resolve_component_styles(
        self,
        theme_id: str | None = None,
        plugin_id: str | None = None,
    ) -> dict[str, str]:
        """Return merged styles: base theme + optional plugin-level overrides."""
        base = dict(self.resolve_theme(theme_id).components.styles)
        if plugin_id and plugin_id in self._plugin_overrides:
            base.update(self._plugin_overrides[plugin_id])
        return base

    def resolve_runtime_palette(self, dark: bool, theme_id: str | None = None) -> dict[str, Any]:
        theme = self.resolve_theme(theme_id)
        colors = theme.tokens.colors

        def color(name: str, fallback: str) -> str:
            return _safe_color(colors.get(name), dark) or fallback

        return {
            "primary": color("primary", "#6366f1"),
            "secondary": color("secondary", "#0ea5e9"),
            "accent": color("accent", "#8b5cf6"),
            "positive": color("positive", "#22c55e"),
            "negative": color("negative", "#ef4444"),
            "info": color("info", "#3b82f6"),
            "warning": color("warning", "#f59e0b"),
        }

    def resolve_css_variables(self, dark: bool, theme_id: str | None = None) -> dict[str, str]:
        """Resolve the full ``--lx-*`` CSS custom-property map for one colour mode.

        This is the single source of truth for the Lyndrix design tokens that
        both the React UI (over HTTP) and NiceGUI consume. Values are derived
        from the theme's semantic ``colors`` where a clean mapping exists; each
        with a hard fallback equal to the canonical Lyndrix UI palette so the
        ``default`` theme reproduces today's look exactly. Variables without a
        clean semantic source (alpha borders, glass, log palette) use
        canonical literals. The Theming v2 Phase-1 categories — radius,
        spacing, typography, shadow, blur, transition, gradient, border — are
        resolved separately via ``_resolve_token_category`` with contract
        defaults as backfill (same value in both colour modes). Any
        ``tokens.json`` ``css_variables[mode]`` overrides are applied last.
        Pure — no side effects.
        """
        theme = self.resolve_theme(theme_id)
        colors = theme.tokens.colors

        def c(name: str, fallback: str) -> str:
            return _safe_color(colors.get(name), dark) or fallback

        if dark:
            css: dict[str, str] = {
                # --- derived from semantic colour tokens ---
                "--lx-bg": c("bg_body", "#0a0e1a"),
                "--lx-surface": c("bg_surface", "#0f1629"),
                "--lx-elevated": c("bg_elevated", "#162040"),
                "--lx-accent": c("primary", "#00d4ff"),
                "--lx-accent-2": c("secondary", "#0ea5e9"),
                "--lx-accent-3": c("accent", "#8b5cf6"),
                "--lx-text": c("text_body", "#f0f6ff"),
                "--lx-text-muted": c("text_muted", "#94a3b8"),
                "--lx-state-up": c("positive", "#22d3ee"),
                "--lx-state-down": c("negative", "#f87171"),
                "--lx-state-paused": c("warning", "#fbbf24"),
                "--lx-warning": c("warning", "#fbbf24"),
                "--lx-state-unknown": c("text_subtle", "#94a3b8"),
                # Semantic state extensions (distinct from the ops --lx-state-*).
                "--lx-state-success": "#10b981",
                "--lx-state-marked": "#6366f1",
                "--lx-state-maintenance": "#a78bfa",
                # Categorical 8-hue palette (qualitative data: phases, entities).
                "--lx-chart-1": "#8b5cf6",
                "--lx-chart-2": "#0ea5e9",
                "--lx-chart-3": "#10b981",
                "--lx-chart-4": "#f59e0b",
                "--lx-chart-5": "#f43f5e",
                "--lx-chart-6": "#6366f1",
                "--lx-chart-7": "#06b6d4",
                "--lx-chart-8": "#14b8a6",
                # --- glass & border surfaces (semantic, themeable) ---
                # Optional colour tokens with the previous canonical literals
                # as fallback, so colour-only packs render unchanged while a
                # theme can now tone glass down/off (solid value = no glass).
                "--lx-surface-glass": c("surface_glass", "rgba(15, 22, 41, 0.58)"),
                "--lx-elevated-glass": c("elevated_glass", "rgba(22, 32, 64, 0.55)"),
                "--lx-glass-border": c("glass_border", "rgba(255, 255, 255, 0.12)"),
                "--lx-border": c("border_accent", "rgba(0, 212, 255, 0.2)"),
                "--lx-border-soft": c("border_soft", "rgba(255, 255, 255, 0.08)"),
            }
        else:
            css = {
                "--lx-bg": c("bg_body", "#f1f5f9"),
                "--lx-surface": c("bg_surface", "#ffffff"),
                "--lx-elevated": c("bg_elevated", "#e2e8f0"),
                "--lx-accent": c("primary", "#0891b2"),
                "--lx-accent-2": c("secondary", "#0284c7"),
                "--lx-accent-3": c("accent", "#7c3aed"),
                "--lx-text": c("text_body", "#0f172a"),
                "--lx-text-muted": c("text_muted", "#64748b"),
                "--lx-state-up": c("positive", "#0891b2"),
                "--lx-state-down": c("negative", "#ef4444"),
                "--lx-state-paused": c("warning", "#f59e0b"),
                "--lx-warning": c("warning", "#f59e0b"),
                "--lx-state-unknown": c("text_subtle", "#94a3b8"),
                "--lx-state-success": "#059669",
                "--lx-state-marked": "#4f46e5",
                "--lx-state-maintenance": "#7c3aed",
                "--lx-chart-1": "#7c3aed",
                "--lx-chart-2": "#0284c7",
                "--lx-chart-3": "#059669",
                "--lx-chart-4": "#d97706",
                "--lx-chart-5": "#e11d48",
                "--lx-chart-6": "#4f46e5",
                "--lx-chart-7": "#0891b2",
                "--lx-chart-8": "#0d9488",
                "--lx-surface-glass": c("surface_glass", "rgba(255, 255, 255, 0.72)"),
                "--lx-elevated-glass": c("elevated_glass", "rgba(255, 255, 255, 0.6)"),
                "--lx-glass-border": c("glass_border", "rgba(0, 0, 0, 0.12)"),
                "--lx-border": c("border_accent", "rgba(8, 145, 178, 0.3)"),
                "--lx-border-soft": c("border_soft", "rgba(0, 0, 0, 0.09)"),
            }

        # Theming v2 Phase-1 categories: same value in both colour modes,
        # each key individually backfilled from the contract default if the
        # pack's tokens.json omits the category/key or the value fails cheap
        # validation. This replaces the old dead --lx-radius-sm/md/lg
        # literals above (6/12/20px, nothing consumed them) with the real,
        # Tailwind-aligned scale.
        for category, defaults, var_names in _TOKEN_CATEGORIES:
            css.update(self._resolve_token_category(theme, category, defaults, var_names))

        # --lx-glow predates the shadow category and stays as an alias of
        # --lx-shadow-glow so existing consumers keep working unchanged.
        css["--lx-glow"] = css["--lx-shadow-glow"]

        # Log palette mirrors the page surface so terminals match the theme.
        css["--lx-log-bg"] = css["--lx-bg"]
        css["--lx-log-fg"] = css["--lx-text"]
        css["--lx-log-accent"] = css["--lx-state-up"]

        # Mode-invariant literals (same in light + dark). The terminal/console
        # variant is intentionally always green-on-black (a raw console reads
        # dark in any theme), distinct from the theme-tracking --lx-log-*. The
        # scrim + on-accent-text are stable overlay/foreground helpers.
        css["--lx-scrim"] = "rgb(0 0 0 / 0.55)"
        css["--lx-on-accent-text"] = "#0a0e1a"
        # Light counterpart: legible on saturated/coloured surfaces.
        css["--lx-on-accent-text-light"] = "#ffffff"
        css["--lx-terminal-bg"] = "#050807"
        css["--lx-terminal-fg"] = "#4ade80"
        css["--lx-terminal-accent"] = "#22d3ee"

        # Optional themed background image (mode-resolved). Served by the asset
        # route at /api/themes/{id}/assets/{file}. Emitted before css_variables
        # so an explicit per-theme override still wins. Default is "none".
        bg_images = getattr(theme.tokens, "background_images", None)
        bg_file = None
        if bg_images is not None:
            bg_file = bg_images.dark if dark else bg_images.light
        # The name ends up inside url("…") — only a plain image file name may.
        if bg_file and not is_safe_asset_filename(bg_file):
            log.debug("Theme '%s': ignoring unsafe background image name", theme.theme_id)
            bg_file = None
        if bg_file:
            active_id = theme_id or settings.DEFAULT_THEME_ID
            url = f"/api/themes/{active_id}/assets/{bg_file}"
            # The asset is served `Cache-Control: immutable` (1y), so swapping the
            # image in place — same filename — would otherwise never reach clients
            # that already cached it. Fingerprint the URL with the file's
            # mtime+size (mirrors the per-user background `?v=` cache-buster) so a
            # content change yields a new URL and busts the immutable cache.
            try:
                st = resolve_within(self.theme_dir(active_id), "assets", bg_file).stat()
                url += f"?v={int(st.st_mtime)}-{st.st_size}"
            except (OSError, ValueError):
                pass
            css["--lx-bg-image"] = f'url("{url}")'
        else:
            css["--lx-bg-image"] = "none"
        css["--lx-bg-image-size"] = "cover"
        css["--lx-bg-image-position"] = "center"

        # Optional per-theme overrides from tokens.json css_variables[mode].
        overrides = getattr(theme.tokens, "css_variables", None)
        if overrides is not None:
            mode_overrides = overrides.dark if dark else overrides.light
            for key, value in (mode_overrides or {}).items():
                # Emitted verbatim as ``name: value;`` — skip anything that is
                # not a custom property with an injection-free value (SC-02).
                if is_valid_css_var_name(key) and is_safe_css_value(value):
                    css[key] = value.strip()
                else:
                    log.debug(
                        "Theme '%s': ignoring unsafe css_variables entry %r",
                        theme.theme_id, str(key)[:40],
                    )

        return css

    @staticmethod
    def _resolve_token_category(
        theme: ThemePack,
        category: str,
        defaults: dict[str, str],
        var_names: dict[str, str],
    ) -> dict[str, str]:
        """Backfill one Phase-1 token category into ``--lx-*`` CSS vars.

        For each key in *defaults*: use the pack's ``tokens.json`` value if
        present and it passes the category's cheap value validator, else fall
        back to the contract default. Never raises — a missing category, a
        missing key, or an invalid value all resolve to the default, so a v1
        colour-only pack (or one with a typo) still renders correctly.
        """
        values = getattr(theme.tokens, category, None) or {}
        validators = TOKEN_VALUE_VALIDATORS.get(category, {})
        resolved: dict[str, str] = {}
        for key, default in defaults.items():
            var_name = var_names[key]
            raw = values.get(key)
            if raw is None:
                resolved[var_name] = default
                continue
            raw_str = str(raw)
            validator = validators.get(key)
            if validator is not None and not validator(raw_str):
                log.warning(
                    "Theme '%s': invalid value for %s.%s (%r) — using default %r",
                    theme.theme_id, category, key, raw_str, default,
                )
                resolved[var_name] = default
            else:
                resolved[var_name] = raw_str
        return resolved

    def register_plugin_overrides(self, plugin_id: str, overrides: dict[str, str]) -> None:
        """Register partial UIStyles overrides for a specific plugin.

        Call via ctx.register_theme_overrides() in the plugin's setup().
        Overrides apply only when resolve_component_styles() is called with
        the matching plugin_id — they do not affect the global UIStyles class.
        """
        self._plugin_overrides[plugin_id] = dict(overrides)

    def unregister_plugin_overrides(self, plugin_id: str) -> None:
        """Drop a plugin's overrides again (called when the plugin is disabled
        or unloaded; its setup() registers them anew)."""
        self._plugin_overrides.pop(plugin_id, None)

    def list_available_themes(self) -> list[str]:
        """All theme IDs on disk: built-in ones plus uploads on the shared storage."""
        ids: set[str] = set()
        for root in (self.base_dir, self.user_dir):
            try:
                if not root.exists():
                    continue
                ids.update(d.name for d in root.iterdir() if d.is_dir() and (d / "tokens.json").exists())
            except OSError:
                continue
        return sorted(ids) if ids else ["default"]


@lru_cache(maxsize=1)
def get_theme_engine() -> ThemeEngine:
    return ThemeEngine()

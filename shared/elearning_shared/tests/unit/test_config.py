"""Unit tests for the environment-based settings."""

from __future__ import annotations

import pytest

from elearning_shared.config import CanvasEnv, Settings, require_env
from elearning_shared.exceptions import ConfigError

_CANVAS_VARS = (
    "CANVAS_BASE_URL",
    "CANVAS_TOKEN",
    "CANVAS_ACCOUNT_ID",
    "CANVAS_BACKDOOR_URL",
    "CANVAS_ADMIN_USERNAME",
    "CANVAS_ADMIN_PASSWORD",
    "CANVAS_ADMIN_TOTP_SECRET",
    "CANVAS_ENV",
    "CANVAS_BASE_URL_TEST",
    "CANVAS_BASE_URL_BETA",
    "CANVAS_BASE_URL_PROD",
    "CANVAS_TOKEN_TEST",
    "CANVAS_TOKEN_BETA",
    "CANVAS_TOKEN_PROD",
)


@pytest.fixture
def clean_env(monkeypatch):
    """Remove Canvas-related env vars so each test starts from empty."""
    for var in _CANVAS_VARS:
        monkeypatch.delenv(var, raising=False)


class TestRequireEnv:
    def test_returns_value_when_set(self, clean_env, monkeypatch):
        """require_env returns the variable's value when set."""
        monkeypatch.setenv("TEST_VAR", "hello")
        assert require_env("TEST_VAR") == "hello"

    def test_raises_config_error_when_unset(self, clean_env):
        """require_env raises ConfigError when the variable is unset."""
        with pytest.raises(ConfigError) as exc_info:
            require_env("NEVER_SET_VAR")
        assert "NEVER_SET_VAR" in str(exc_info.value)

    def test_raises_config_error_when_empty_string(self, clean_env, monkeypatch):
        """require_env treats an empty string as unset."""
        monkeypatch.setenv("EMPTY_VAR", "")
        with pytest.raises(ConfigError):
            require_env("EMPTY_VAR")

    def test_error_message_mentions_dotenv(self, clean_env):
        """The error message tells the user to add the variable to .env."""
        with pytest.raises(ConfigError) as exc_info:
            require_env("MISSING")
        # The helper hint about .env should be present.
        assert ".env" in str(exc_info.value)


class TestCanvasSettings:
    def test_reads_base_url(self, clean_env, monkeypatch):
        """canvas_base_url reads CANVAS_BASE_URL."""
        monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.example.edu")
        assert Settings().canvas_base_url == "https://canvas.example.edu"

    def test_reads_token(self, clean_env, monkeypatch):
        """canvas_token reads CANVAS_TOKEN."""
        monkeypatch.setenv("CANVAS_TOKEN", "abc123")
        assert Settings().canvas_token == "abc123"

    def test_account_id_is_int(self, clean_env, monkeypatch):
        """canvas_account_id is returned as an int."""
        monkeypatch.setenv("CANVAS_ACCOUNT_ID", "42")
        value = Settings().canvas_account_id
        assert value == 42
        assert isinstance(value, int)

    def test_missing_base_url_raises_with_name(self, clean_env):
        """A missing CANVAS_BASE_URL raises ConfigError naming it."""
        with pytest.raises(ConfigError) as exc_info:
            _ = Settings().canvas_base_url
        assert "CANVAS_BASE_URL" in str(exc_info.value)


class TestCanvasEnvSwitching:
    """
    CANVAS_ENV is optional and additive: unset, canvas_base_url/canvas_token
    behave exactly as TestCanvasSettings above proves. Set, they switch to
    the matching _TEST/_BETA/_PROD pair instead.
    """

    def test_canvas_env_defaults_to_none(self, clean_env):
        """canvas_env is None when CANVAS_ENV is unset."""
        assert Settings().canvas_env is None

    def test_unset_canvas_env_leaves_plain_vars_working(self, clean_env, monkeypatch):
        """Without CANVAS_ENV the plain CANVAS_BASE_URL/CANVAS_TOKEN are used."""
        # Backward-compatibility guarantee: an existing tool's plain .env,
        # with no CANVAS_ENV line at all, is completely unaffected.
        monkeypatch.setenv("CANVAS_BASE_URL", "https://plain.example.edu")
        monkeypatch.setenv("CANVAS_TOKEN", "plain-token")
        s = Settings()
        assert s.canvas_env is None
        assert s.canvas_base_url == "https://plain.example.edu"
        assert s.canvas_token == "plain-token"

    def test_canvas_env_parses_valid_values(self, clean_env, monkeypatch):
        """test/beta/prod (any case) parse to the matching CanvasEnv."""
        monkeypatch.setenv("CANVAS_ENV", "test")
        assert Settings().canvas_env is CanvasEnv.TEST
        monkeypatch.setenv("CANVAS_ENV", "BETA")
        assert Settings().canvas_env is CanvasEnv.BETA
        monkeypatch.setenv("CANVAS_ENV", " prod ")
        assert Settings().canvas_env is CanvasEnv.PROD

    def test_canvas_env_invalid_value_raises_config_error(self, clean_env, monkeypatch):
        """An unknown CANVAS_ENV value raises ConfigError."""
        monkeypatch.setenv("CANVAS_ENV", "staging")
        with pytest.raises(ConfigError) as exc_info:
            _ = Settings().canvas_env
        assert "staging" in str(exc_info.value)
        assert "test" in str(exc_info.value)

    def test_test_env_reads_test_pair(self, clean_env, monkeypatch):
        """CANVAS_ENV=test reads the _TEST URL and token."""
        monkeypatch.setenv("CANVAS_ENV", "test")
        monkeypatch.setenv("CANVAS_BASE_URL_TEST", "https://test.example.edu/")
        monkeypatch.setenv("CANVAS_TOKEN_TEST", "test-token")
        s = Settings()
        assert s.canvas_base_url == "https://test.example.edu"  # trailing slash stripped
        assert s.canvas_token == "test-token"

    def test_beta_env_reads_beta_pair(self, clean_env, monkeypatch):
        """CANVAS_ENV=beta reads the _BETA URL and token."""
        monkeypatch.setenv("CANVAS_ENV", "beta")
        monkeypatch.setenv("CANVAS_BASE_URL_BETA", "https://beta.example.edu")
        monkeypatch.setenv("CANVAS_TOKEN_BETA", "beta-token")
        s = Settings()
        assert s.canvas_base_url == "https://beta.example.edu"
        assert s.canvas_token == "beta-token"

    def test_prod_env_reads_prod_pair(self, clean_env, monkeypatch):
        """CANVAS_ENV=prod reads the _PROD URL and token."""
        monkeypatch.setenv("CANVAS_ENV", "prod")
        monkeypatch.setenv("CANVAS_BASE_URL_PROD", "https://prod.example.edu")
        monkeypatch.setenv("CANVAS_TOKEN_PROD", "prod-token")
        s = Settings()
        assert s.canvas_base_url == "https://prod.example.edu"
        assert s.canvas_token == "prod-token"

    def test_test_env_never_falls_back_to_prod_pair(self, clean_env, monkeypatch):
        """Selecting test never silently falls back to the prod credentials."""
        # The whole point of the split: a TEST run must not silently pick up
        # a PROD credential just because it's the only one set.
        monkeypatch.setenv("CANVAS_ENV", "test")
        monkeypatch.setenv("CANVAS_BASE_URL_PROD", "https://prod.example.edu")
        monkeypatch.setenv("CANVAS_TOKEN_PROD", "prod-token")
        s = Settings()
        with pytest.raises(ConfigError) as exc_info:
            _ = s.canvas_base_url
        assert "CANVAS_BASE_URL_TEST" in str(exc_info.value)
        with pytest.raises(ConfigError) as exc_info:
            _ = s.canvas_token
        assert "CANVAS_TOKEN_TEST" in str(exc_info.value)

    def test_missing_pair_for_selected_env_raises_with_name(self, clean_env, monkeypatch):
        """A missing pair for the selected tier raises ConfigError naming the variable."""
        monkeypatch.setenv("CANVAS_ENV", "beta")
        with pytest.raises(ConfigError) as exc_info:
            _ = Settings().canvas_base_url
        assert "CANVAS_BASE_URL_BETA" in str(exc_info.value)

    def test_account_id_not_split_by_env(self, clean_env, monkeypatch):
        """CANVAS_ACCOUNT_ID is the same whichever tier is selected."""
        # CANVAS_ACCOUNT_ID is shared across all three tiers, matching the
        # reference publish_courses tool this option was promoted from.
        monkeypatch.setenv("CANVAS_ENV", "prod")
        monkeypatch.setenv("CANVAS_ACCOUNT_ID", "99")
        assert Settings().canvas_account_id == 99


class TestLtiSettings:
    """LTI credentials are lazy — unused properties never raise."""

    def test_construction_does_not_raise_without_lti_vars(self, clean_env):
        """Settings can be built with no LTI variables set."""
        # Just creating Settings() must not raise even with all LTI vars unset.
        _ = Settings()

    def test_missing_backdoor_url_raises_on_access(self, clean_env):
        """Reading canvas_backdoor_url without the variable raises ConfigError."""
        with pytest.raises(ConfigError):
            _ = Settings().canvas_backdoor_url

    def test_missing_admin_username_raises_on_access(self, clean_env):
        """Reading canvas_admin_username without the variable raises ConfigError."""
        with pytest.raises(ConfigError):
            _ = Settings().canvas_admin_username

    def test_missing_admin_password_raises_on_access(self, clean_env):
        """Reading canvas_admin_password without the variable raises ConfigError."""
        with pytest.raises(ConfigError):
            _ = Settings().canvas_admin_password

    def test_totp_secret_returns_none_when_unset(self, clean_env):
        """The optional TOTP secret is None when unset."""
        assert Settings().canvas_admin_totp_secret is None

    def test_totp_secret_returns_none_when_empty(self, clean_env, monkeypatch):
        """The optional TOTP secret is None when empty."""
        monkeypatch.setenv("CANVAS_ADMIN_TOTP_SECRET", "")
        assert Settings().canvas_admin_totp_secret is None

    def test_totp_secret_returns_value_when_set(self, clean_env, monkeypatch):
        """The TOTP secret is returned when set."""
        monkeypatch.setenv("CANVAS_ADMIN_TOTP_SECRET", "JBSWY3DPEHPK3PXP")
        assert Settings().canvas_admin_totp_secret == "JBSWY3DPEHPK3PXP"


class TestSubclassingPattern:
    """Tools that extend Settings can reuse require_env for consistent errors."""

    def test_subclass_can_add_own_property(self, clean_env, monkeypatch):
        """A tool's Settings subclass can add its own property."""
        monkeypatch.setenv("MY_TOOL_VAR", "value")

        class ToolSettings(Settings):
            @property
            def my_tool_var(self) -> str:
                return require_env("MY_TOOL_VAR")

        assert ToolSettings().my_tool_var == "value"

    def test_subclass_property_raises_config_error_when_missing(self, clean_env):
        """A subclass property built on require_env raises ConfigError when missing."""
        class ToolSettings(Settings):
            @property
            def missing_var(self) -> str:
                return require_env("MISSING_VAR")

        with pytest.raises(ConfigError):
            _ = ToolSettings().missing_var

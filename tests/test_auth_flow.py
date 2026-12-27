from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from custom_components.foodsharing.config_flow import validate_credentials
from custom_components.foodsharing.coordinator import FoodsharingCoordinator


@pytest.mark.asyncio
async def test_full_authentication_flow():
    """Test the full authentication flow including 2FA challenge and session recovery."""

    email = "test@example.com"
    password = "password123"
    totp = "123456"

    with patch(
        "custom_components.foodsharing.config_flow.async_create_clientsession"
    ) as mock_session_getter:
        mock_session = MagicMock(spec=aiohttp.ClientSession)
        mock_session_getter.return_value = mock_session
        hass = MagicMock()

        # 1. Test Initial Login (Triggering 2FA)
        mock_resp_2fa = AsyncMock()
        mock_resp_2fa.status = 403
        mock_resp_2fa.json.return_value = {
            "code": "2fa_required",
            "message": "2FA required",
        }

        mock_resp_login_page = AsyncMock()
        mock_resp_login_page.status = 200
        mock_resp_login_page.text.return_value = "login page"

        mock_session.get.return_value.__aenter__.return_value = mock_resp_login_page
        mock_session.post.return_value.__aenter__.return_value = mock_resp_2fa

        res = await validate_credentials(hass, email, password)
        assert res == {"2fa_required": True}

        # 2. Test TOTP Verification
        mock_resp_success = AsyncMock()
        mock_resp_success.status = 200
        mock_resp_success.json.return_value = {"id": 123}
        mock_session.post.return_value.__aenter__.return_value = mock_resp_success

        # Mocking the ID from /api/users/current after success
        mock_resp_current = AsyncMock()
        mock_resp_current.status = 200
        mock_resp_current.json.return_value = {"id": 123}
        mock_session.get.return_value.__aenter__.return_value = mock_resp_current

        res_totp = await validate_credentials(hass, email, password, totp=totp)
        assert res_totp == "123"

        # 3. Test Coordinator Session Recovery
        with patch(
            "custom_components.foodsharing.coordinator.async_get_clientsession",
            return_value=mock_session,
        ):
            coordinator = FoodsharingCoordinator(hass, email, password)
            coordinator.session = mock_session

            login_ok = await coordinator.login()
            assert login_ok is True
            assert coordinator.user_id == "123"


@pytest.mark.asyncio
async def test_coordinator_reauth_recovery():
    """Test coordinator handles 401 and recovers via login."""
    hass = MagicMock()
    email = "test@example.com"
    password = "password123"

    mock_session = MagicMock(spec=aiohttp.ClientSession)
    with (
        patch(
            "custom_components.foodsharing.coordinator.async_get_clientsession",
            return_value=mock_session,
        ),
        patch.object(
            coordinator_init := FoodsharingCoordinator(hass, email, password),
            "login",
            return_value=True,
        ) as mock_login,
    ):
        coordinator = coordinator_init
        coordinator.session = mock_session

        mock_resp_fail = AsyncMock()
        mock_resp_fail.status = 401

        mock_resp_ok = AsyncMock()
        mock_resp_ok.status = 200
        mock_resp_ok.json.return_value = []

        # Simulate 401 on first call (for all parallel tasks), success on second after login
        # asyncio.gather will call session.get multiple times.
        # We need enough responses to satisfy the first gather (4 calls) and then the second gather (4 calls).
        mock_session.get.return_value.__aenter__.side_effect = [
            mock_resp_fail,
            mock_resp_fail,
            mock_resp_fail,
            mock_resp_fail,  # First gather
            mock_resp_ok,
            mock_resp_ok,
            mock_resp_ok,
            mock_resp_ok,  # Second gather
        ]

        # This will call _fetch_all_data, which will encounter 401 and trigger login()
        await coordinator._async_update_data()

        assert mock_login.called
        assert mock_login.call_count == 1


@pytest.mark.asyncio
async def test_validate_credentials_401_with_totp_not_misclassified(caplog):
    """HTTP 401 with 'email, password or code are invalid' must return False and log WARNING."""
    import logging

    with patch(
        "custom_components.foodsharing.config_flow.async_create_clientsession"
    ) as mock_session_getter:
        mock_session = MagicMock(spec=aiohttp.ClientSession)
        mock_session.cookie_jar = aiohttp.CookieJar()
        mock_session_getter.return_value = mock_session

        mock_login_page = AsyncMock()
        mock_login_page.status = 200
        mock_login_page.text.return_value = "login"
        mock_session.get.return_value.__aenter__.return_value = mock_login_page

        mock_resp_401 = AsyncMock()
        mock_resp_401.status = 401
        mock_resp_401.json.return_value = {
            "message": "email, password or code are invalid",
            "code": 401,
        }
        mock_session.post.return_value.__aenter__.return_value = mock_resp_401

        with caplog.at_level(logging.WARNING):
            res = await validate_credentials(
                MagicMock(), "user@example.com", "pw", totp="123 456"
            )

        assert res is False
        assert "Login failed (401)" in caplog.text
        sent_payload = mock_session.post.call_args.kwargs["json"]
        assert sent_payload["code"] == "123456"


@pytest.mark.asyncio
async def test_validate_credentials_persist_session_saves_cookie_and_updates_coordinator(
    tmp_path,
):
    """persist_session=True must save FS_SESSID and hydrate an existing coordinator."""
    from http.cookies import SimpleCookie

    from yarl import URL

    from custom_components.foodsharing.const import CSRF_COOKIE, DOMAIN, SESSION_COOKIE

    hass = MagicMock()
    hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))

    async def _run_exec(fn, *args):
        return fn(*args)

    hass.async_add_executor_job = AsyncMock(side_effect=_run_exec)
    (tmp_path / ".storage").mkdir(parents=True, exist_ok=True)

    coord = MagicMock()
    coord._2fa_pending = True
    hass.data = {DOMAIN: {"accounts": {"user@example.com": coord}}}

    with patch(
        "custom_components.foodsharing.config_flow.async_create_clientsession"
    ) as mock_session_getter:
        mock_session = MagicMock(spec=aiohttp.ClientSession)
        jar = aiohttp.CookieJar()
        sc = SimpleCookie()
        sc[SESSION_COOKIE] = "sess_abc"
        sc[SESSION_COOKIE]["domain"] = ".foodsharing.de"
        sc[CSRF_COOKIE] = "csrf_xyz"
        sc[CSRF_COOKIE]["domain"] = ".foodsharing.de"
        jar.update_cookies(sc, URL("https://foodsharing.de"))
        mock_session.cookie_jar = jar
        mock_session_getter.return_value = mock_session

        mock_login_page = AsyncMock()
        mock_login_page.status = 200
        mock_login_page.text.return_value = "login"
        mock_session.get.return_value.__aenter__.return_value = mock_login_page

        mock_resp_ok = AsyncMock()
        mock_resp_ok.status = 200
        mock_resp_ok.json.return_value = {"id": 42}
        mock_session.post.return_value.__aenter__.return_value = mock_resp_ok

        res = await validate_credentials(
            hass, "user@example.com", "pw", totp="123-456", persist_session=True
        )

    assert res == "42"
    coord._restore_cookies.assert_called_once_with(
        {SESSION_COOKIE: "sess_abc", CSRF_COOKIE: "csrf_xyz"}
    )
    assert coord.user_id == "42"
    assert coord._xsrf_token == "csrf_xyz"
    assert coord._2fa_pending is False
    saved = tmp_path / ".storage" / "foodsharing_session_user_example_com.json"
    assert saved.exists()

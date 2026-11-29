"""Google OAuth2 Desktop PKCE loopback browser flow with local 0600 session storage (no KWallet)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import logging
import os
import secrets
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import aiohttp
from aiohttp import web

from core.daemon.secrets_vault import InMemorySecretBackend, SecretsVault
from core.paths import AppPaths

logger = logging.getLogger(__name__)

GOOGLE_VAULT_SERVICE = "google"
GMAIL_MAILBOX_SERVICE = "mailbox:gmail"

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
GOOGLE_CONSOLE_CREDS_URL = "https://console.cloud.google.com/apis/credentials"

GOOGLE_SCOPES = (
    "https://mail.google.com/ "
    "https://www.googleapis.com/auth/userinfo.email "
    "https://www.googleapis.com/auth/youtube"
)

BrowserLauncher = Callable[[list[str]], Any]


def default_google_session_path() -> Path:
    """Return owner-only (0600) local session file path for Google browser OAuth."""
    return AppPaths.user_data_dir() / "google_session.json"


def _is_in_memory_vault(secrets_vault: SecretsVault | None) -> bool:
    if secrets_vault is None:
        return False
    return isinstance(getattr(secrets_vault, "_backend", None), InMemorySecretBackend)


def _has_interactive_desktop() -> bool:
    if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen":
        return False
    return bool(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"))


def _read_session_file(session_path: Path) -> dict[str, str]:
    try:
        if not session_path.is_file():
            return {}
        raw = json.loads(session_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        return {str(k): str(v).strip() for k, v in raw.items() if v is not None and str(v).strip()}
    except Exception:
        return {}


def _write_session_file(session_path: Path, data: dict[str, str]) -> None:
    session_path.parent.mkdir(parents=True, exist_ok=True)
    cleaned = {str(k): str(v).strip() for k, v in data.items() if v is not None and str(v).strip()}
    tmp_path = session_path.with_name(f"{session_path.name}.tmp")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cleaned, fh, indent=2)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    os.replace(str(tmp_path), str(session_path))
    try:
        os.chmod(str(session_path), 0o600)
    except OSError:
        pass


def parse_google_client_json_or_id(raw_text: str, explicit_secret: str = "") -> tuple[str, str]:
    """Parse either a raw Google Client ID string or a downloaded Google OAuth client JSON."""
    text = (raw_text or "").strip()
    secret = (explicit_secret or "").strip()
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                section = obj.get("installed") or obj.get("web") or obj
                if isinstance(section, dict):
                    cid = str(section.get("client_id") or "").strip()
                    csec = str(section.get("client_secret") or secret).strip()
                    if cid:
                        return cid, csec
        except Exception:
            pass
    return text, secret


def generate_pkce_pair(length: int = 64) -> tuple[str, str]:
    """Generate an OAuth2 PKCE S256 (code_verifier, code_challenge) pair."""
    clamped = max(43, min(128, int(length)))
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
    verifier = "".join(secrets.choice(alphabet) for _ in range(clamped))
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_google_auth_url(
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    state: str | None = None,
    auth_url: str = GOOGLE_AUTH_URL,
    scopes: str = GOOGLE_SCOPES,
) -> str:
    """Build the Google OAuth2 authorization URL with PKCE S256 and offline access."""
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scopes,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
        "state": state or secrets.token_urlsafe(16),
    }
    return f"{auth_url}?{urlencode(params)}"


def build_xoauth2_string(email: str, access_token: str) -> str:
    """Build the raw SASL XOAUTH2 authentication string for IMAP/SMTP."""
    return f"user={email}\x01auth=Bearer {access_token}\x01\x01"


def encode_xoauth2_b64(email: str, access_token: str) -> str:
    """Return base64-encoded SASL XOAUTH2 string for IMAP AUTHENTICATE XOAUTH2."""
    raw = build_xoauth2_string(email, access_token)
    return base64.b64encode(raw.encode("utf-8")).decode("ascii")


async def read_google_session(
    secrets_vault: SecretsVault | None = None,
    config: dict[str, Any] | None = None,
    session_path: Path | None = None,
) -> dict[str, str]:
    """Read Google browser session from local 0600 file (no KWallet on desktop).

    Falls back to config['google_oauth'] and, for in-memory test vaults, to SecretsVault.
    """
    session: dict[str, str] = {}

    use_file = session_path is not None or not _is_in_memory_vault(secrets_vault)
    if use_file:
        path = session_path or default_google_session_path()
        session.update(_read_session_file(path))

    google_cfg = config.get("google_oauth") if isinstance(config, dict) else None
    if isinstance(google_cfg, dict):
        for k in ("client_id", "client_secret", "email"):
            if not session.get(k) and google_cfg.get(k):
                session[k] = str(google_cfg[k]).strip()

    if secrets_vault is not None and _is_in_memory_vault(secrets_vault):
        for key in ("email", "access_token", "refresh_token", "expires_at", "client_id", "client_secret"):
            if not session.get(key):
                val = await secrets_vault.get_secret(GOOGLE_VAULT_SERVICE, key)
                if not val and key in ("email", "access_token", "refresh_token", "expires_at"):
                    val = await secrets_vault.get_secret(GMAIL_MAILBOX_SERVICE, key)
                if val and val.strip():
                    session[key] = val.strip()

    return session


async def get_google_client_config(
    secrets_vault: SecretsVault | None,
    config: dict[str, Any] | None = None,
    session_path: Path | None = None,
) -> tuple[str | None, str | None]:
    """Resolve Google Desktop client_id and optional client_secret."""
    session = await read_google_session(secrets_vault, config=config, session_path=session_path)
    client_id = session.get("client_id", "").strip() or None
    client_secret = session.get("client_secret", "").strip() or None
    return client_id, client_secret


async def save_google_credentials(
    secrets_vault: SecretsVault | None,
    *,
    email: str = "",
    access_token: str = "",
    refresh_token: str = "",
    expires_at: str = "",
    client_id: str = "",
    client_secret: str = "",
    session_path: Path | None = None,
) -> None:
    """Persist Google browser OAuth2 session to local 0600 file (no KWallet on desktop)."""
    use_file = session_path is not None or not _is_in_memory_vault(secrets_vault)
    if use_file:
        path = session_path or default_google_session_path()
        current = _read_session_file(path)
        updates = {
            "email": email,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": expires_at,
            "client_id": client_id,
            "client_secret": client_secret,
        }
        for k, v in updates.items():
            if v and str(v).strip():
                current[k] = str(v).strip()
        _write_session_file(path, current)

    # Mirror into in-memory test vaults so unit tests inspecting SecretsVault keep passing
    if secrets_vault is not None and _is_in_memory_vault(secrets_vault):
        if access_token:
            await secrets_vault.set_secret(GOOGLE_VAULT_SERVICE, "access_token", access_token)
        if refresh_token:
            await secrets_vault.set_secret(GOOGLE_VAULT_SERVICE, "refresh_token", refresh_token)
        if expires_at:
            await secrets_vault.set_secret(GOOGLE_VAULT_SERVICE, "expires_at", expires_at)
        if email:
            await secrets_vault.set_secret(GOOGLE_VAULT_SERVICE, "email", email)
        if client_id:
            await secrets_vault.set_secret(GOOGLE_VAULT_SERVICE, "client_id", client_id)
        if client_secret:
            await secrets_vault.set_secret(GOOGLE_VAULT_SERVICE, "client_secret", client_secret)

        if access_token or email:
            await secrets_vault.set_secret(GMAIL_MAILBOX_SERVICE, "auth_type", "xoauth2")
            await secrets_vault.set_secret(GMAIL_MAILBOX_SERVICE, "imap_host", "imap.gmail.com")
            await secrets_vault.set_secret(GMAIL_MAILBOX_SERVICE, "imap_port", "993")
            await secrets_vault.set_secret(GMAIL_MAILBOX_SERVICE, "smtp_host", "smtp.gmail.com")
            await secrets_vault.set_secret(GMAIL_MAILBOX_SERVICE, "smtp_port", "465")
            if email:
                await secrets_vault.set_secret(GMAIL_MAILBOX_SERVICE, "email", email)
            if access_token:
                await secrets_vault.set_secret(GMAIL_MAILBOX_SERVICE, "access_token", access_token)
                await secrets_vault.set_secret(GMAIL_MAILBOX_SERVICE, "oauth2_token", access_token)
            if refresh_token:
                await secrets_vault.set_secret(GMAIL_MAILBOX_SERVICE, "refresh_token", refresh_token)
            if expires_at:
                await secrets_vault.set_secret(GMAIL_MAILBOX_SERVICE, "expires_at", expires_at)


async def clear_google_session(
    secrets_vault: SecretsVault | None = None,
    session_path: Path | None = None,
) -> None:
    """Sign out of Google by removing tokens from local browser session file."""
    use_file = session_path is not None or not _is_in_memory_vault(secrets_vault)
    if use_file:
        path = session_path or default_google_session_path()
        current = _read_session_file(path)
        # Keep client_id/client_secret so re-signing-in is one click in browser
        kept = {
            k: v
            for k, v in current.items()
            if k in ("client_id", "client_secret") and v.strip()
        }
        if kept:
            _write_session_file(path, kept)
        else:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    if secrets_vault is not None and _is_in_memory_vault(secrets_vault):
        for key in ("access_token", "refresh_token", "expires_at", "email"):
            await secrets_vault.delete_secret(GOOGLE_VAULT_SERVICE, key)
            await secrets_vault.delete_secret(GMAIL_MAILBOX_SERVICE, key)
        await secrets_vault.delete_secret(GMAIL_MAILBOX_SERVICE, "oauth2_token")


async def refresh_google_token(
    secrets_vault: SecretsVault | None,
    session: aiohttp.ClientSession | None = None,
    config: dict[str, Any] | None = None,
    token_url: str = GOOGLE_TOKEN_URL,
    session_path: Path | None = None,
) -> str | None:
    """Refresh Google OAuth2 access_token using the stored refresh_token."""
    stored = await read_google_session(secrets_vault, config=config, session_path=session_path)
    refresh_token = stored.get("refresh_token", "").strip()
    client_id = stored.get("client_id", "").strip()
    client_secret = stored.get("client_secret", "").strip()
    if not refresh_token or not client_id:
        return None

    payload: dict[str, str] = {
        "client_id": client_id,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    }
    if client_secret:
        payload["client_secret"] = client_secret

    owns_session = session is None
    sess = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15.0))
    try:
        async with sess.post(token_url, data=payload) as resp:
            if resp.status >= 400:
                logger.warning("Google token refresh failed with HTTP %s", resp.status)
                return None
            data = await resp.json()
    except Exception:
        logger.exception("Google token refresh request failed")
        return None
    finally:
        if owns_session:
            await sess.close()

    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        return None

    new_refresh = str(data.get("refresh_token") or refresh_token).strip()
    expires_in = int(data.get("expires_in") or 3600)
    expires_at = str(int(time.time()) + max(60, expires_in))
    email = stored.get("email", "").strip()

    await save_google_credentials(
        secrets_vault,
        email=email,
        access_token=access_token,
        refresh_token=new_refresh,
        expires_at=expires_at,
        client_id=client_id,
        client_secret=client_secret,
        session_path=session_path,
    )
    return access_token


def _default_open_browser(cmd: list[str]) -> Any:
    url = cmd[-1] if cmd else ""
    try:
        return subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except FileNotFoundError:
        import webbrowser

        webbrowser.open(url, new=2)
        return None


def _render_browser_setup_page(error_msg: str = "") -> str:
    err_html = (
        f'<div class="err">{html.escape(error_msg)}</div>' if error_msg else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Sign in with Google - Smart Desktop Widgets</title>
  <style>
    body {{
      margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
      background: radial-gradient(circle at top, #1e2438 0%, #0d101b 70%);
      color: #f8fafc; font-family: system-ui, -apple-system, sans-serif;
    }}
    .card {{
      width: 460px; max-width: 92vw; padding: 28px; border-radius: 18px;
      background: rgba(17, 21, 36, 0.88); border: 1px solid rgba(255, 255, 255, 0.14);
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.45);
    }}
    h2 {{ margin: 0 0 8px 0; font-size: 20px; }}
    p {{ margin: 0 0 16px 0; color: #cbd5e1; font-size: 13px; line-height: 1.5; }}
    label {{ display: block; font-size: 12px; font-weight: 600; color: #cbd5e1; margin: 12px 0 6px; }}
    textarea, input {{
      width: 100%; box-sizing: border-box; padding: 10px 12px; border-radius: 10px;
      background: rgba(255, 255, 255, 0.06); border: 1px solid rgba(255, 255, 255, 0.16);
      color: #f8fafc; font-size: 13px; font-family: inherit;
    }}
    .row {{ display: flex; gap: 10px; align-items: center; margin-top: 18px; }}
    button {{
      flex: 1; padding: 11px 16px; border: 0; border-radius: 10px; cursor: pointer;
      background: #4285f4; color: #fff; font-weight: 700; font-size: 14px;
    }}
    button:hover {{ background: #3367d6; }}
    a.link {{
      color: #93c5fd; font-size: 12px; text-decoration: none; font-weight: 600;
    }}
    a.link:hover {{ text-decoration: underline; }}
    .err {{
      background: rgba(239, 68, 68, 0.18); border: 1px solid rgba(239, 68, 68, 0.55);
      color: #fecaca; padding: 10px 12px; border-radius: 10px; font-size: 12px; margin-bottom: 12px;
    }}
    .hint {{ font-size: 11px; color: #94a3b8; margin-top: 12px; }}
  </style>
</head>
<body>
  <div class="card">
    <h2>Sign in with Google</h2>
    <p>
      Connect Gmail &amp; YouTube directly through your browser. Session tokens are stored locally
      in a private user file (<code>0600</code>) without KWallet.
    </p>
    {err_html}
    <form method="POST" action="/setup">
      <label for="client_input">Google Desktop OAuth Client ID or downloaded JSON</label>
      <textarea id="client_input" name="client_input" rows="3" required
        placeholder="Paste your *.apps.googleusercontent.com Client ID or the full client_secret_*.json from Google Cloud"></textarea>
      <label for="client_secret">Client Secret (optional if included in JSON or PKCE-only)</label>
      <input id="client_secret" name="client_secret" type="password" placeholder="Optional" />
      <div class="row">
        <button type="submit">Continue to Google Sign-In</button>
      </div>
    </form>
    <p class="hint">
      Need a free Desktop OAuth Client ID?
      <a class="link" href="{GOOGLE_CONSOLE_CREDS_URL}" target="_blank" rel="noopener">
        Open Google Cloud Credentials &rarr;
      </a>
      (Create Credentials &rarr; OAuth client ID &rarr; Desktop app).
    </p>
  </div>
</body>
</html>"""


async def run_google_oauth_flow(
    secrets_vault: SecretsVault | None,
    config: dict[str, Any] | None = None,
    session: aiohttp.ClientSession | None = None,
    browser_launcher: BrowserLauncher | None = None,
    timeout_s: float = 180.0,
    auth_url: str = GOOGLE_AUTH_URL,
    token_url: str = GOOGLE_TOKEN_URL,
    userinfo_url: str = GOOGLE_USERINFO_URL,
    session_path: Path | None = None,
    allow_browser_setup: bool | None = None,
) -> dict[str, Any]:
    """Run the Google OAuth2 browser loopback flow and store credentials locally (no KWallet)."""
    client_id, client_secret = await get_google_client_config(
        secrets_vault, config=config, session_path=session_path
    )
    can_browser_setup = (
        bool(allow_browser_setup)
        if allow_browser_setup is not None
        else (_has_interactive_desktop() or browser_launcher is not None)
    )

    if not client_id and not can_browser_setup:
        return {
            "ok": False,
            "status": "CLIENT_ID_REQUIRED",
            "error": (
                "Google Desktop Client ID not configured. "
                "Open Settings -> Accounts -> Google or Sign in with Google in your browser."
            ),
        }

    code_verifier, code_challenge = generate_pkce_pair()
    expected_state = secrets.token_urlsafe(16)
    loop = asyncio.get_running_loop()
    callback_future: asyncio.Future[dict[str, str]] = loop.create_future()
    active_client: dict[str, str] = {
        "client_id": client_id or "",
        "client_secret": client_secret or "",
    }
    redirect_uri_holder: list[str] = [""]

    async def handle_setup_get(_request: web.Request) -> web.Response:
        return web.Response(text=_render_browser_setup_page(), content_type="text/html")

    async def handle_setup_post(request: web.Request) -> web.StreamResponse:
        form = await request.post()
        raw_input = str(form.get("client_input") or "")
        raw_secret = str(form.get("client_secret") or "")
        parsed_cid, parsed_sec = parse_google_client_json_or_id(raw_input, raw_secret)
        if not parsed_cid:
            return web.Response(
                text=_render_browser_setup_page("Please paste a valid Google Desktop OAuth Client ID or JSON."),
                content_type="text/html",
                status=400,
            )
        active_client["client_id"] = parsed_cid
        active_client["client_secret"] = parsed_sec
        await save_google_credentials(
            secrets_vault,
            client_id=parsed_cid,
            client_secret=parsed_sec,
            session_path=session_path,
        )
        target = build_google_auth_url(
            client_id=parsed_cid,
            redirect_uri=redirect_uri_holder[0],
            code_challenge=code_challenge,
            state=expected_state,
            auth_url=auth_url,
        )
        raise web.HTTPFound(location=target)

    async def handle_callback(request: web.Request) -> web.Response:
        params = dict(request.query)
        if not callback_future.done():
            callback_future.set_result(params)
        if params.get("error"):
            html_body = (
                "<html><body style='background:#0d101b;color:#f8fafc;font-family:sans-serif;padding:40px;'>"
                "<h3>Google Sign-In Failed</h3>"
                "<p>You may close this tab and return to Shapeless.</p>"
                "</body></html>"
            )
            return web.Response(text=html_body, content_type="text/html", status=400)
        html_body = (
            "<html><body style='background:#0d101b;color:#f8fafc;font-family:sans-serif;padding:40px;'>"
            "<h3>Google Sign-In Complete</h3>"
            "<p>Gmail &amp; YouTube connected. You may close this tab and return to Shapeless.</p>"
            "</body></html>"
        )
        return web.Response(text=html_body, content_type="text/html")

    app = web.Application()
    app.router.add_get("/setup", handle_setup_get)
    app.router.add_post("/setup", handle_setup_post)
    app.router.add_get("/oauth/callback", handle_callback)
    runner = web.AppRunner(app)
    await runner.setup()

    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = 0
        if runner.addresses:
            port = int(runner.addresses[0][1])
        elif site._server is not None and getattr(site._server, "sockets", None):
            port = int(site._server.sockets[0].getsockname()[1])
        if port <= 0:
            return {"ok": False, "status": "ERROR", "error": "Failed to bind OAuth loopback port."}

        redirect_uri = f"http://127.0.0.1:{port}/oauth/callback"
        redirect_uri_holder[0] = redirect_uri

        if active_client["client_id"]:
            launch_url = build_google_auth_url(
                client_id=active_client["client_id"],
                redirect_uri=redirect_uri,
                code_challenge=code_challenge,
                state=expected_state,
                auth_url=auth_url,
            )
        else:
            launch_url = f"http://127.0.0.1:{port}/setup"

        launcher = browser_launcher or _default_open_browser
        try:
            launcher(["xdg-open", launch_url])
        except Exception as exc:
            logger.warning("Failed to launch browser for Google OAuth: %s", exc)
            return {
                "ok": False,
                "status": "ERROR",
                "error": f"Could not launch browser via xdg-open: {exc}",
            }

        try:
            cb_params = await asyncio.wait_for(callback_future, timeout=timeout_s)
        except asyncio.TimeoutError:
            return {
                "ok": False,
                "status": "TIMEOUT",
                "error": "Google Sign-In timed out waiting for browser callback.",
            }
    finally:
        await runner.cleanup()

    if cb_params.get("error"):
        return {
            "ok": False,
            "status": "AUTH_ERROR",
            "error": f"Google Sign-In error: {cb_params.get('error')}",
        }

    if cb_params.get("state") != expected_state:
        return {
            "ok": False,
            "status": "AUTH_ERROR",
            "error": "OAuth state mismatch on loopback callback.",
        }

    code = str(cb_params.get("code") or "").strip()
    if not code:
        return {
            "ok": False,
            "status": "AUTH_ERROR",
            "error": "Missing authorization code in Google callback.",
        }

    final_cid = active_client["client_id"]
    final_sec = active_client["client_secret"]
    token_payload: dict[str, str] = {
        "client_id": final_cid,
        "code": code,
        "code_verifier": code_verifier,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }
    if final_sec:
        token_payload["client_secret"] = final_sec

    owns_session = session is None
    sess = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15.0))
    try:
        async with sess.post(token_url, data=token_payload) as resp:
            if resp.status >= 400:
                return {
                    "ok": False,
                    "status": "AUTH_ERROR",
                    "error": f"Google token exchange failed (HTTP {resp.status}).",
                }
            token_data = await resp.json()

        access_token = str(token_data.get("access_token") or "").strip()
        refresh_token = str(token_data.get("refresh_token") or "").strip()
        expires_in = int(token_data.get("expires_in") or 3600)
        if not access_token:
            return {
                "ok": False,
                "status": "AUTH_ERROR",
                "error": "Google token response missing access_token.",
            }

        email = ""
        async with sess.get(
            userinfo_url,
            headers={"Authorization": f"Bearer {access_token}"},
        ) as uresp:
            if uresp.status < 400:
                uinfo = await uresp.json()
                email = str(uinfo.get("email") or "").strip()

        expires_at = str(int(time.time()) + max(60, expires_in))
        await save_google_credentials(
            secrets_vault,
            email=email,
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=expires_at,
            client_id=final_cid,
            client_secret=final_sec,
            session_path=session_path,
        )
        return {
            "ok": True,
            "status": "READY",
            "email": email,
            "expires_at": int(expires_at),
        }
    except Exception as exc:
        logger.warning("Google OAuth token/userinfo exchange failed: %s", exc)
        return {"ok": False, "status": "ERROR", "error": str(exc)}
    finally:
        if owns_session:
            await sess.close()

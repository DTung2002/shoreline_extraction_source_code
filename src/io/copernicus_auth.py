from __future__ import annotations

import os
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

COPERNICUS_TOKEN_URL = (
    "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
)
DEFAULT_CLIENT_ID = "cdse-public"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env.copernicus"
_TOKEN_CACHE = {}


def is_copernicus_dataspace_url(url: str) -> bool:
    parsed = urlparse(str(url))
    hostname = (parsed.hostname or "").lower()
    return parsed.scheme in {"http", "https"} and hostname.endswith("dataspace.copernicus.eu")


def _load_env_file(env_path: Path) -> dict:
    if not env_path.exists():
        return {}

    values = {}
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _resolve_setting(key: str, env: dict, file_values: dict, default=None):
    value = env.get(key)
    if value in (None, ""):
        value = file_values.get(key)
    if value in (None, ""):
        return default
    return value


def get_copernicus_access_token(
    *,
    env: dict | None = None,
    env_path: Path | None = None,
    request_post=None,
    force_refresh: bool = False,
) -> str:
    env = os.environ if env is None else env
    env_path = DEFAULT_ENV_PATH if env_path is None else Path(env_path)
    request_post = requests.post if request_post is None else request_post
    file_values = _load_env_file(env_path)

    inline_token = _resolve_setting("COPERNICUS_ACCESS_TOKEN", env, file_values)
    if inline_token:
        return inline_token

    username = _resolve_setting("COPERNICUS_USERNAME", env, file_values)
    password = _resolve_setting("COPERNICUS_PASSWORD", env, file_values)
    client_id = _resolve_setting("COPERNICUS_CLIENT_ID", env, file_values, DEFAULT_CLIENT_ID)
    client_secret = _resolve_setting("COPERNICUS_CLIENT_SECRET", env, file_values, "")
    totp = _resolve_setting("COPERNICUS_TOTP", env, file_values)
    token_url = _resolve_setting("COPERNICUS_TOKEN_URL", env, file_values, COPERNICUS_TOKEN_URL)

    if not username or not password:
        raise RuntimeError(
            "Copernicus Dataspace credentials are required for remote CDSE asset access. "
            "Set COPERNICUS_ACCESS_TOKEN or COPERNICUS_USERNAME/COPERNICUS_PASSWORD in the "
            "environment, or create a .env.copernicus file in the project root."
        )

    cache_key = (token_url, client_id, username, client_secret, totp)
    now = time.time()
    cached = _TOKEN_CACHE.get(cache_key)
    if not force_refresh and cached and cached["expires_at"] > now + 60.0:
        return cached["token"]

    request_data = {
        "client_id": client_id,
        "grant_type": "password",
        "username": username,
        "password": password,
    }
    if client_secret:
        request_data["client_secret"] = client_secret
    if totp:
        request_data["totp"] = totp

    response = request_post(token_url, data=request_data, timeout=60)
    try:
        response.raise_for_status()
    except requests.RequestException as exc:
        response_text = ""
        try:
            response_text = response.text[:500]
        except Exception:
            response_text = ""
        if response_text:
            raise RuntimeError(
                f"Copernicus token request failed: {exc}. Response: {response_text}"
            ) from exc
        raise RuntimeError(f"Copernicus token request failed: {exc}") from exc

    payload = response.json()
    access_token = payload.get("access_token")
    if not access_token:
        raise RuntimeError("Copernicus token response did not include an access_token.")

    expires_in = int(payload.get("expires_in", 600))
    _TOKEN_CACHE[cache_key] = {
        "token": access_token,
        "expires_at": now + max(expires_in, 120),
    }
    return access_token

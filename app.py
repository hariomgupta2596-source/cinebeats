"""CineBeats FastAPI web application.

Supports:
- Server Spotify app (Authorization Code + Client Credentials fallback)
- Bring-Your-Own Spotify Premium App via Authorization Code with PKCE (S256):
  users paste only their own Client ID (no Client Secret sent to or stored by the server)
- Graceful 403 / no-Premium fallback with direct open.spotify.com search links
- Strict Spotify Personal Tier OpenAPI & error handling compliance
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, TypeVar
from urllib.parse import quote, urlencode

import requests
import spotipy
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from poster_utils import poster_url_to_base64
from spotify_client import (
    REQUIRED_SCOPES,
    create_soundtrack_playlist,
    get_album_tracks,
    search_soundtrack_albums,
)
from tmdb_client import search_movie

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / "public"
SESSION_COOKIE = "cinebeats_session"
STATE_COOKIE = "cinebeats_oauth_state"
ALLOWED_POSTER_PREFIX = "https://image.tmdb.org/"
CLIENT_ID_PATTERN = re.compile(r"^[a-zA-Z0-9]{16,64}$")

# Minimal short-lived in-memory caches strictly to reduce Personal Tier quota usage.
CACHE_TTL_SECONDS = 300
CACHE_MAX_ENTRIES = 64
_search_cache: OrderedDict[tuple[str, str], tuple[float, dict[str, Any]]] = OrderedDict()
_tracks_cache: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
_cc_token_cache: dict[str, Any] = {"token": None, "expires_at": 0.0}
_ephemeral_secret = secrets.token_hex(32)

T = TypeVar("T")

app = FastAPI(title="CineBeats", version="1.2.0")


class PkceStartRequest(BaseModel):
    client_id: str = Field(..., max_length=128)


class CreatePlaylistRequest(BaseModel):
    movie_title: str = Field(..., min_length=1, max_length=200)
    movie_year: str = Field(default="", max_length=10)
    poster_url: str | None = None
    album_name: str = Field(..., min_length=1, max_length=200)
    album_artists: str = Field(default="", max_length=200)
    track_uris: list[str] = Field(..., min_length=1, max_length=200)
    public: bool = False


def _spotify_search_url(title: str, year: str = "") -> str:
    query = f"{title.strip()} soundtrack".strip()
    if year.strip():
        query = f"{title.strip()} {year.strip()} soundtrack"
    return f"https://open.spotify.com/search/{quote(query)}"


def _cache_get(cache: OrderedDict[Any, tuple[float, dict[str, Any]]], key: Any) -> dict[str, Any] | None:
    entry = cache.get(key)
    if not entry:
        return None
    expires_at, value = entry
    if time.time() > expires_at:
        cache.pop(key, None)
        return None
    cache.move_to_end(key)
    return value


def _cache_set(cache: OrderedDict[Any, tuple[float, dict[str, Any]]], key: Any, value: dict[str, Any]) -> None:
    cache[key] = (time.time() + CACHE_TTL_SECONDS, value)
    cache.move_to_end(key)
    while len(cache) > CACHE_MAX_ENTRIES:
        cache.popitem(last=False)


def _signing_key() -> bytes:
    configured = os.getenv("SESSION_SECRET", "").strip()
    if configured:
        return hashlib.sha256(configured.encode("utf-8")).digest()
    sp_secret = os.getenv("SPOTIPY_CLIENT_SECRET", "").strip()
    if sp_secret:
        return hashlib.sha256(f"{sp_secret}:cinebeats-session-v1".encode("utf-8")).digest()
    return _ephemeral_secret.encode("utf-8")


def _sign_payload(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_payload(token: str | None) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    expected = hmac.new(_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        padded = b64 + "=" * (-len(b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        if not isinstance(data, dict):
            return None
        if data.get("exp") and time.time() > float(data["exp"]):
            return None
        return data
    except Exception:
        return None


def _is_https(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return proto.split(",")[0].strip().lower() == "https"


def _get_redirect_uri(request: Request) -> str:
    explicit = os.getenv("SPOTIPY_REDIRECT_URI", "").strip()
    if explicit and "localhost" not in explicit.lower():
        if not (_is_https(request) and "127.0.0.1" in explicit):
            return explicit
    scheme = "https" if _is_https(request) else "http"
    host = request.headers.get("x-forwarded-host", request.headers.get("host", "127.0.0.1:8000"))
    host = host.split(",")[0].strip()
    if host.startswith("localhost"):
        host = host.replace("localhost", "127.0.0.1", 1)
    return f"{scheme}://{host}/api/auth/callback"


def _spotify_configured() -> bool:
    return bool(os.getenv("SPOTIPY_CLIENT_ID", "").strip() and os.getenv("SPOTIPY_CLIENT_SECRET", "").strip())


def _tmdb_configured() -> bool:
    return bool(os.getenv("TMDB_API_KEY", "").strip())


def _make_pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).decode("ascii").rstrip("=")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def _make_spotify_client(access_token: str) -> spotipy.Spotify:
    # retries=0 / status_retries=0 prevents Spotipy from blindly retrying 429 QUOTA_EXCEEDED.
    return spotipy.Spotify(auth=access_token, retries=0, status_retries=0, requests_timeout=15)


def _is_quota_exceeded(exc: spotipy.SpotifyException) -> bool:
    reason_raw = getattr(exc, "reason", None)
    if isinstance(reason_raw, str) and "QUOTA_EXCEEDED" in reason_raw.upper():
        return True
    msg = str(getattr(exc, "msg", "") or "")
    return "QUOTA_EXCEEDED" in msg.upper()


def _parse_retry_after(exc: spotipy.SpotifyException) -> int | None:
    headers = getattr(exc, "headers", None) or {}
    for k, v in headers.items():
        if str(k).lower() == "retry-after":
            try:
                return max(1, int(float(v)))
            except Exception:
                return None
    return None


def _spotify_error_response(
    exc: spotipy.SpotifyException,
    spotify_search_url: str | None = None,
) -> JSONResponse:
    """Return structured JSON for documented Spotify Web API HTTP errors."""
    status = int(getattr(exc, "http_status", 502) or 502)
    extra: dict[str, Any] = {}
    if spotify_search_url:
        extra["spotify_search_url"] = spotify_search_url

    if status == 400:
        return JSONResponse(
            {"detail": "Spotify rejected the request (400 Bad Request). Please verify your input.", "code": "bad_request", **extra},
            status_code=400,
        )
    if status == 401:
        return JSONResponse(
            {"detail": "Spotify session expired or unauthorized (401). Please reconnect your Spotify account.", "code": "unauthorized", "action": "open_byo_modal", **extra},
            status_code=401,
        )
    if status == 403:
        return JSONResponse(
            {
                "detail": (
                    "The server's default Spotify app returned 403 Forbidden because it requires an active "
                    "Spotify Premium owner subscription (or your account isn't on its allowlist). "
                    "Connect your own Spotify Premium app (no Client Secret needed) or open the soundtrack directly on Spotify."
                ),
                "code": "spotify_forbidden_403",
                "action": "open_byo_modal",
                **extra,
            },
            status_code=403,
        )
    if status == 404:
        return JSONResponse(
            {"detail": "The requested Spotify album or playlist was not found (404).", "code": "not_found", **extra},
            status_code=404,
        )
    if status == 429:
        if _is_quota_exceeded(exc):
            return JSONResponse(
                {
                    "detail": (
                        "Spotify Personal Tier quota exceeded (429 QUOTA_EXCEEDED). "
                        "Automatic retries are paused to protect quota — use your own Spotify app or try again later."
                    ),
                    "code": "quota_exceeded",
                    "action": "open_byo_modal",
                    **extra,
                },
                status_code=429,
            )
        retry_after = _parse_retry_after(exc)
        wait_note = f"Please wait {retry_after} seconds" if retry_after else "Please wait a moment"
        headers = {"Retry-After": str(retry_after)} if retry_after else None
        return JSONResponse(
            {"detail": f"Spotify rate limit reached (429). {wait_note} and try again.", "code": "rate_limited", **extra},
            status_code=429,
            headers=headers,
        )
    if status in (500, 502, 503):
        return JSONResponse(
            {"detail": f"Spotify is temporarily unavailable (HTTP {status}). Please try again shortly.", "code": "spotify_unavailable", **extra},
            status_code=502,
        )
    return JSONResponse(
        {"detail": f"Spotify API error (HTTP {status}).", "code": "spotify_error", **extra},
        status_code=502,
    )


def _call_spotify_safe(
    fn: Callable[[], T],
    max_retries: int = 2,
    spotify_search_url: str | None = None,
) -> tuple[T | None, JSONResponse | None]:
    """Execute a Spotify call; never retry QUOTA_EXCEEDED, honor short Retry-After."""
    attempts = 0
    while True:
        try:
            return fn(), None
        except spotipy.SpotifyException as exc:
            if exc.http_status == 429 and not _is_quota_exceeded(exc) and attempts < max_retries:
                retry_after = _parse_retry_after(exc) or 1
                if retry_after <= 5:
                    time.sleep(retry_after)
                    attempts += 1
                    continue
            return None, _spotify_error_response(exc, spotify_search_url=spotify_search_url)


def _set_session_cookie(response: Response, request: Request, session: dict[str, Any]) -> None:
    has_refresh = bool(session.get("refresh_token"))
    max_age = 7 * 24 * 3600 if has_refresh else max(60, int(session.get("expires_at", time.time() + 3600) - time.time()))
    session_copy = dict(session)
    session_copy["exp"] = time.time() + max_age
    response.set_cookie(
        SESSION_COOKIE,
        _sign_payload(session_copy),
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
    )


def _refresh_spotify_token(refresh_token: str, session: dict[str, Any]) -> dict[str, Any] | None:
    if not refresh_token:
        return None

    flow = session.get("flow", "server")
    if flow == "pkce":
        client_id = str(session.get("client_id") or "").strip()
        if not client_id:
            return None
        resp = requests.post(
            "https://accounts.spotify.com/api/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
            },
            timeout=15,
        )
    else:
        client_id = os.getenv("SPOTIPY_CLIENT_ID", "").strip()
        client_secret = os.getenv("SPOTIPY_CLIENT_SECRET", "").strip()
        if not client_id or not client_secret:
            return None
        resp = requests.post(
            "https://accounts.spotify.com/api/token",
            auth=(client_id, client_secret),
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
            timeout=15,
        )

    if not resp.ok:
        return None
    data = resp.json()
    if not data.get("access_token"):
        return None
    return data


def _resolve_user_session(request: Request) -> tuple[dict[str, Any] | None, bool, bool]:
    session = _verify_payload(request.cookies.get(SESSION_COOKIE))
    if not session or not session.get("access_token"):
        return None, False, False

    expires_at = float(session.get("expires_at") or 0)
    if expires_at and time.time() < expires_at - 60:
        return session, False, False

    refresh_token = session.get("refresh_token")
    if not refresh_token:
        return None, False, True

    refreshed = _refresh_spotify_token(str(refresh_token), session)
    if not refreshed:
        return None, False, True

    new_session = dict(session)
    new_session["access_token"] = refreshed["access_token"]
    new_session["expires_at"] = time.time() + int(refreshed.get("expires_in", 3600))
    if refreshed.get("refresh_token"):
        new_session["refresh_token"] = refreshed["refresh_token"]
    return new_session, True, False


def _get_client_credentials_token() -> tuple[str | None, JSONResponse | None]:
    now = time.time()
    if _cc_token_cache["token"] and now < float(_cc_token_cache["expires_at"]) - 60:
        return str(_cc_token_cache["token"]), None
    client_id = os.getenv("SPOTIPY_CLIENT_ID", "").strip()
    client_secret = os.getenv("SPOTIPY_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        return None, JSONResponse(
            {
                "detail": "Connect your own Spotify Premium app (Client ID only) to search soundtracks and create playlists.",
                "code": "spotify_not_configured",
                "action": "open_byo_modal",
            },
            status_code=503,
        )
    resp = requests.post(
        "https://accounts.spotify.com/api/token",
        auth=(client_id, client_secret),
        data={"grant_type": "client_credentials"},
        timeout=15,
    )
    if not resp.ok:
        if resp.status_code == 429:
            return None, JSONResponse(
                {
                    "detail": "Spotify rate limit or quota reached. Connect your own Spotify Premium app or try again later.",
                    "code": "quota_exceeded",
                    "action": "open_byo_modal",
                },
                status_code=429,
            )
        return None, JSONResponse(
            {
                "detail": "Server Spotify credentials were rejected. Connect your own Spotify Premium app instead.",
                "code": "spotify_credentials_rejected",
                "action": "open_byo_modal",
            },
            status_code=502,
        )
    data = resp.json()
    _cc_token_cache["token"] = data["access_token"]
    _cc_token_cache["expires_at"] = now + float(data.get("expires_in", 3600))
    return str(data["access_token"]), None


def _get_read_spotify_client(
    request: Request,
) -> tuple[spotipy.Spotify | None, dict[str, Any] | None, bool, bool, JSONResponse | None]:
    session, refreshed, needs_clear = _resolve_user_session(request)
    if session and session.get("access_token"):
        return _make_spotify_client(str(session["access_token"])), session, refreshed, needs_clear, None
    token, err = _get_client_credentials_token()
    if err:
        return None, None, False, needs_clear, err
    return _make_spotify_client(str(token)), None, False, needs_clear, None


@app.get("/", include_in_schema=False)
def root() -> FileResponse:
    index_path = PUBLIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found.")
    return FileResponse(index_path)


@app.get("/black-hole.js", include_in_schema=False)
def black_hole_js() -> FileResponse:
    js_path = PUBLIC_DIR / "black-hole.js"
    if not js_path.exists():
        raise HTTPException(status_code=404, detail="black-hole.js not found.")
    return FileResponse(js_path, media_type="application/javascript")


@app.get("/audio-engine.js", include_in_schema=False)
def audio_engine_js() -> FileResponse:
    js_path = PUBLIC_DIR / "audio-engine.js"
    if not js_path.exists():
        raise HTTPException(status_code=404, detail="audio-engine.js not found.")
    return FileResponse(js_path, media_type="application/javascript")


@app.get("/icon.png", include_in_schema=False)
def icon_png() -> FileResponse:
    return FileResponse(PUBLIC_DIR / "icon.png", media_type="image/png")


@app.get("/favicon.png", include_in_schema=False)
def favicon_png() -> FileResponse:
    return FileResponse(PUBLIC_DIR / "favicon.png", media_type="image/png")


@app.get("/favicon.ico", include_in_schema=False)
def favicon_ico() -> FileResponse:
    return FileResponse(PUBLIC_DIR / "favicon.ico", media_type="image/x-icon")


@app.get("/apple-touch-icon.png", include_in_schema=False)
def apple_touch_icon() -> FileResponse:
    return FileResponse(PUBLIC_DIR / "apple-touch-icon.png", media_type="image/png")


@app.get("/api/health")
def health(request: Request) -> dict[str, Any]:
    return {
        "ok": True,
        "tier": "personal",
        "supports_byo_pkce": True,
        "configured": {
            "tmdb": _tmdb_configured(),
            "spotify": _spotify_configured(),
        },
        "redirect_uri": _get_redirect_uri(request),
    }


@app.get("/api/auth/status")
def auth_status(request: Request) -> JSONResponse:
    session, refreshed, needs_clear = _resolve_user_session(request)
    user = session.get("user") if session else None
    custom_cid = str(session.get("client_id") or "") if session and session.get("flow") == "pkce" else ""
    payload = {
        "authenticated": bool(session and session.get("access_token")),
        "user": user,
        "auth_mode": session.get("flow") if session else None,
        "custom_client_id_tail": custom_cid[-4:] if len(custom_cid) >= 4 else None,
        "tier": "personal",
        "supports_byo_pkce": True,
        "spotify_configured": _spotify_configured(),
        "tmdb_configured": _tmdb_configured(),
        "redirect_uri": _get_redirect_uri(request),
    }
    response = JSONResponse(payload)
    if refreshed and session:
        _set_session_cookie(response, request, session)
    elif needs_clear:
        response.delete_cookie(SESSION_COOKIE)
    return response


@app.post("/api/auth/pkce/start")
def auth_pkce_start(request: Request, body: PkceStartRequest) -> JSONResponse:
    """Start Authorization Code with PKCE using the user's OWN Spotify app Client ID (no secret needed)."""
    client_id = body.client_id.strip()
    if not CLIENT_ID_PATTERN.match(client_id):
        raise HTTPException(
            status_code=400,
            detail="Invalid Spotify Client ID format. Copy the 32-character Client ID from your Spotify Developer Dashboard.",
        )

    state = secrets.token_urlsafe(24)
    verifier, challenge = _make_pkce_pair()
    redirect_uri = _get_redirect_uri(request)
    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": REQUIRED_SCOPES,
        "state": state,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
        "show_dialog": "true",
    }
    auth_url = f"https://accounts.spotify.com/authorize?{urlencode(params)}"
    response = JSONResponse({"auth_url": auth_url, "redirect_uri": redirect_uri})
    response.set_cookie(
        STATE_COOKIE,
        _sign_payload(
            {
                "flow": "pkce",
                "client_id": client_id,
                "code_verifier": verifier,
                "state": state,
                "exp": time.time() + 600,
            }
        ),
        max_age=600,
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
    )
    return response


@app.get("/api/auth/login")
def auth_login(request: Request) -> RedirectResponse:
    """Start server-app OAuth (falls back to opening the BYO PKCE modal if server app isn't configured)."""
    client_id = os.getenv("SPOTIPY_CLIENT_ID", "").strip()
    if not _spotify_configured():
        return RedirectResponse("/?setup=1", status_code=302)

    state = secrets.token_urlsafe(24)
    redirect_uri = _get_redirect_uri(request)
    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": REQUIRED_SCOPES,
        "state": state,
        "show_dialog": "false",
    }
    response = RedirectResponse(
        f"https://accounts.spotify.com/authorize?{urlencode(params)}",
        status_code=302,
    )
    response.set_cookie(
        STATE_COOKIE,
        _sign_payload({"flow": "server", "state": state, "exp": time.time() + 600}),
        max_age=600,
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
    )
    return response


@app.get("/api/auth/callback")
def auth_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    if error:
        return RedirectResponse(f"/?error={quote(error)}", status_code=302)

    state_data = _verify_payload(request.cookies.get(STATE_COOKIE))
    if not code or not state or not state_data or not hmac.compare_digest(str(state_data.get("state", "")), state):
        return RedirectResponse("/?error=invalid_oauth_state", status_code=302)

    flow = str(state_data.get("flow", "server"))
    redirect_uri = _get_redirect_uri(request)

    if flow == "pkce":
        client_id = str(state_data.get("client_id") or "").strip()
        code_verifier = str(state_data.get("code_verifier") or "").strip()
        if not client_id or not code_verifier:
            return RedirectResponse("/?error=invalid_oauth_state", status_code=302)
        token_resp = requests.post(
            "https://accounts.spotify.com/api/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": code_verifier,
            },
            timeout=15,
        )
    else:
        client_id = os.getenv("SPOTIPY_CLIENT_ID", "").strip()
        client_secret = os.getenv("SPOTIPY_CLIENT_SECRET", "").strip()
        token_resp = requests.post(
            "https://accounts.spotify.com/api/token",
            auth=(client_id, client_secret),
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            },
            timeout=15,
        )

    if not token_resp.ok:
        return RedirectResponse("/?error=token_exchange_failed", status_code=302)

    token_data = token_resp.json()
    access_token = token_data.get("access_token")
    refresh_token = token_data.get("refresh_token")
    expires_in = int(token_data.get("expires_in", 3600))
    if not access_token:
        return RedirectResponse("/?error=missing_access_token", status_code=302)

    user_info: dict[str, Any] = {"id": "", "display_name": "Spotify User", "image": None}
    try:
        sp = _make_spotify_client(access_token)
        me = sp.me() or {}
        images = me.get("images") or []
        user_info = {
            "id": me.get("id", ""),
            "display_name": me.get("display_name") or me.get("id") or "Spotify User",
            "image": images[0]["url"] if images else None,
        }
    except spotipy.SpotifyException as exc:
        if exc.http_status == 403:
            return RedirectResponse("/?error=spotify_forbidden_403", status_code=302)
    except Exception:
        pass

    session_data: dict[str, Any] = {
        "flow": flow,
        "client_id": client_id if flow == "pkce" else "",
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at": time.time() + expires_in,
        "user": user_info,
    }
    response = RedirectResponse("/?connected=1", status_code=302)
    response.delete_cookie(STATE_COOKIE)
    _set_session_cookie(response, request, session_data)
    return response


@app.post("/api/auth/logout")
def auth_logout() -> JSONResponse:
    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE)
    response.delete_cookie(STATE_COOKIE)
    return response


@app.get("/api/movies")
def api_search_movies(q: str = Query(..., min_length=1, max_length=120)) -> dict[str, Any]:
    if not _tmdb_configured():
        raise HTTPException(
            status_code=503,
            detail="TMDB_API_KEY is not configured yet. Add it in Vercel Project Settings → Environment Variables.",
        )
    try:
        movies = search_movie(q.strip(), limit=6)
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else 502
        raise HTTPException(status_code=502, detail=f"TMDB API error (HTTP {status}).")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    return {
        "movies": [
            {
                "id": m.movie_id,
                "title": m.title,
                "year": m.year,
                "overview": m.overview,
                "poster_url": m.poster_url,
                "spotify_search_url": _spotify_search_url(m.title, m.year),
            }
            for m in movies
        ]
    }


@app.get("/api/soundtracks")
def api_search_soundtracks(
    request: Request,
    title: str = Query(..., min_length=1, max_length=160),
    year: str = Query(default="", max_length=10),
) -> JSONResponse:
    search_url = _spotify_search_url(title, year)
    norm_key = (title.strip().lower(), year.strip())
    cached = _cache_get(_search_cache, norm_key)
    if cached is not None:
        return JSONResponse(cached)

    sp, session, refreshed, needs_clear, client_err = _get_read_spotify_client(request)
    if client_err or sp is None:
        return client_err or JSONResponse({"detail": "Spotify unavailable."}, status_code=502)

    albums, err_resp = _call_spotify_safe(
        lambda: search_soundtrack_albums(sp, title.strip(), year.strip(), limit=10),
        spotify_search_url=search_url,
    )
    if err_resp:
        if needs_clear:
            err_resp.delete_cookie(SESSION_COOKIE)
        return err_resp

    payload = {
        "spotify_search_url": search_url,
        "albums": [
            {
                "id": a.album_id,
                "name": a.name,
                "artists": a.artists,
                "release_year": a.release_year,
                "total_tracks": a.total_tracks,
                "external_url": a.external_url or search_url,
                "image_url": a.image_url or None,
            }
            for a in (albums or [])[:6]
        ],
    }
    _cache_set(_search_cache, norm_key, payload)

    response = JSONResponse(payload)
    if refreshed and session:
        _set_session_cookie(response, request, session)
    elif needs_clear:
        response.delete_cookie(SESSION_COOKIE)
    return response


@app.get("/api/albums/{album_id}/tracks")
def api_album_tracks(request: Request, album_id: str) -> JSONResponse:
    cached = _cache_get(_tracks_cache, album_id)
    if cached is not None:
        return JSONResponse(cached)

    sp, session, refreshed, needs_clear, client_err = _get_read_spotify_client(request)
    if client_err or sp is None:
        return client_err or JSONResponse({"detail": "Spotify unavailable."}, status_code=502)

    album_url = f"https://open.spotify.com/album/{quote(album_id)}"
    tracks, err_resp = _call_spotify_safe(
        lambda: get_album_tracks(sp, album_id),
        spotify_search_url=album_url,
    )
    if err_resp:
        if needs_clear:
            err_resp.delete_cookie(SESSION_COOKIE)
        return err_resp

    items = [
        {
            "id": t.get("id"),
            "name": t.get("name") or "Untitled",
            "uri": t.get("uri"),
            "duration_ms": t.get("duration_ms") or 0,
            "track_number": t.get("track_number") or 0,
            "artists": ", ".join(a.get("name", "") for a in t.get("artists", [])),
            "external_url": t.get("external_urls", {}).get("spotify", album_url),
        }
        for t in (tracks or [])
        if t.get("uri")
    ]
    payload = {
        "album_url": album_url,
        "tracks": items,
        "total_duration_ms": sum(i["duration_ms"] for i in items),
    }
    _cache_set(_tracks_cache, album_id, payload)

    response = JSONResponse(payload)
    if refreshed and session:
        _set_session_cookie(response, request, session)
    elif needs_clear:
        response.delete_cookie(SESSION_COOKIE)
    return response


@app.post("/api/playlists")
def api_create_playlist(request: Request, body: CreatePlaylistRequest) -> JSONResponse:
    search_url = _spotify_search_url(body.movie_title, body.movie_year)
    session, refreshed, needs_clear = _resolve_user_session(request)
    if not session or not session.get("access_token"):
        err = JSONResponse(
            {
                "detail": "Connect your own Spotify Premium app (Client ID only) to create playlists on your account.",
                "code": "unauthorized",
                "action": "open_byo_modal",
                "spotify_search_url": search_url,
            },
            status_code=401,
        )
        if needs_clear:
            err.delete_cookie(SESSION_COOKIE)
        return err

    valid_uris = [u for u in body.track_uris if isinstance(u, str) and u.startswith("spotify:track:")]
    if not valid_uris:
        raise HTTPException(status_code=400, detail="No valid Spotify track URIs provided.")

    cover_b64: str | None = None
    cover_size_kb: float | None = None
    cover_error: str | None = None

    if body.poster_url:
        if not body.poster_url.startswith(ALLOWED_POSTER_PREFIX):
            cover_error = "Poster URL must originate from image.tmdb.org."
        else:
            try:
                cover_b64 = poster_url_to_base64(body.poster_url)
                cover_size_kb = round(len(cover_b64.encode("ascii")) / 1024, 1)
            except Exception as exc:
                cover_error = str(exc)

    movie_label = f"{body.movie_title} ({body.movie_year})" if body.movie_year else body.movie_title
    playlist_name = f"{movie_label} - Official Soundtrack"
    description = f"Soundtrack for {movie_label} • Album: {body.album_name}"
    if body.album_artists:
        description += f" ({body.album_artists})"

    sp = _make_spotify_client(str(session["access_token"]))
    playlist, err_resp = _call_spotify_safe(
        lambda: create_soundtrack_playlist(
            sp=sp,
            name=playlist_name,
            track_uris=valid_uris,
            description=description,
            public=body.public,
            cover_b64=cover_b64,
        ),
        max_retries=1,
        spotify_search_url=search_url,
    )
    if err_resp or playlist is None:
        return err_resp or JSONResponse({"detail": "Playlist creation failed."}, status_code=502)

    payload = {
        "id": playlist.get("id"),
        "name": playlist_name,
        "url": playlist.get("external_urls", {}).get("spotify", ""),
        "track_count": len(valid_uris),
        "cover_uploaded": bool(cover_b64),
        "cover_size_kb": cover_size_kb,
        "cover_error": cover_error,
    }
    response = JSONResponse(payload)
    if refreshed:
        _set_session_cookie(response, request, session)
    return response

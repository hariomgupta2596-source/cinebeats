"""CineBeats FastAPI web application (Vercel serverless compatible)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import requests
import spotipy
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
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

_cc_token_cache: dict[str, Any] = {"token": None, "expires_at": 0.0}
_ephemeral_secret = secrets.token_hex(32)

app = FastAPI(title="CineBeats", version="1.0.0")


class CreatePlaylistRequest(BaseModel):
    movie_title: str = Field(..., min_length=1, max_length=200)
    movie_year: str = Field(default="", max_length=10)
    poster_url: str | None = None
    album_name: str = Field(..., min_length=1, max_length=200)
    album_artists: str = Field(default="", max_length=200)
    track_uris: list[str] = Field(..., min_length=1, max_length=200)
    public: bool = False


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
        # Prefer explicit value unless it's a local loopback URI on a deployed HTTPS origin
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


def _get_user_session(request: Request) -> dict[str, Any] | None:
    return _verify_payload(request.cookies.get(SESSION_COOKIE))


def _get_client_credentials_token() -> str:
    now = time.time()
    if _cc_token_cache["token"] and now < _cc_token_cache["expires_at"] - 60:
        return str(_cc_token_cache["token"])
    client_id = os.getenv("SPOTIPY_CLIENT_ID", "").strip()
    client_secret = os.getenv("SPOTIPY_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise HTTPException(
            status_code=503,
            detail="Spotify credentials are not configured yet. Add SPOTIPY_CLIENT_ID and SPOTIPY_CLIENT_SECRET in Vercel Environment Variables.",
        )
    resp = requests.post(
        "https://accounts.spotify.com/api/token",
        auth=(client_id, client_secret),
        data={"grant_type": "client_credentials"},
        timeout=15,
    )
    if not resp.ok:
        raise HTTPException(
            status_code=502,
            detail=f"Could not obtain Spotify access token (HTTP {resp.status_code}).",
        )
    data = resp.json()
    _cc_token_cache["token"] = data["access_token"]
    _cc_token_cache["expires_at"] = now + float(data.get("expires_in", 3600))
    return str(data["access_token"])


def _get_read_spotify_client(request: Request) -> spotipy.Spotify:
    session = _get_user_session(request)
    if session and session.get("access_token"):
        return spotipy.Spotify(auth=session["access_token"])
    return spotipy.Spotify(auth=_get_client_credentials_token())


@app.get("/", include_in_schema=False)
def root() -> FileResponse:
    index_path = PUBLIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found.")
    return FileResponse(index_path)


@app.get("/api/health")
def health(request: Request) -> dict[str, Any]:
    return {
        "ok": True,
        "configured": {
            "tmdb": _tmdb_configured(),
            "spotify": _spotify_configured(),
        },
        "redirect_uri": _get_redirect_uri(request),
    }


@app.get("/api/auth/status")
def auth_status(request: Request) -> dict[str, Any]:
    session = _get_user_session(request)
    user = session.get("user") if session else None
    return {
        "authenticated": bool(session and session.get("access_token")),
        "user": user,
        "spotify_configured": _spotify_configured(),
        "tmdb_configured": _tmdb_configured(),
        "redirect_uri": _get_redirect_uri(request),
    }


@app.get("/api/auth/login")
def auth_login(request: Request) -> RedirectResponse:
    client_id = os.getenv("SPOTIPY_CLIENT_ID", "").strip()
    if not _spotify_configured():
        return RedirectResponse("/?error=spotify_not_configured", status_code=302)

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
        _sign_payload({"state": state, "exp": time.time() + 600}),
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
        return RedirectResponse(f"/?error={error}", status_code=302)

    state_data = _verify_payload(request.cookies.get(STATE_COOKIE))
    if not code or not state or not state_data or not hmac.compare_digest(str(state_data.get("state", "")), state):
        return RedirectResponse("/?error=invalid_oauth_state", status_code=302)

    client_id = os.getenv("SPOTIPY_CLIENT_ID", "").strip()
    client_secret = os.getenv("SPOTIPY_CLIENT_SECRET", "").strip()
    redirect_uri = _get_redirect_uri(request)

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
    expires_in = int(token_data.get("expires_in", 3600))
    if not access_token:
        return RedirectResponse("/?error=missing_access_token", status_code=302)

    user_info: dict[str, Any] = {"id": "", "display_name": "Spotify User", "image": None}
    try:
        sp = spotipy.Spotify(auth=access_token)
        me = sp.me() or {}
        images = me.get("images") or []
        user_info = {
            "id": me.get("id", ""),
            "display_name": me.get("display_name") or me.get("id") or "Spotify User",
            "image": images[0]["url"] if images else None,
        }
    except Exception:
        pass

    session_token = _sign_payload(
        {
            "access_token": access_token,
            "user": user_info,
            "exp": time.time() + max(60, expires_in - 30),
        }
    )
    response = RedirectResponse("/?connected=1", status_code=302)
    response.delete_cookie(STATE_COOKIE)
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        max_age=max(60, expires_in - 30),
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
    )
    return response


@app.post("/api/auth/logout")
def auth_logout() -> JSONResponse:
    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE)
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
            }
            for m in movies
        ]
    }


@app.get("/api/soundtracks")
def api_search_soundtracks(
    request: Request,
    title: str = Query(..., min_length=1, max_length=160),
    year: str = Query(default="", max_length=10),
) -> dict[str, Any]:
    sp = _get_read_spotify_client(request)
    try:
        albums = search_soundtrack_albums(sp, title.strip(), year.strip(), limit=10)
    except spotipy.SpotifyException as exc:
        raise HTTPException(status_code=502, detail=f"Spotify API error: {exc.msg}")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    return {
        "albums": [
            {
                "id": a.album_id,
                "name": a.name,
                "artists": a.artists,
                "release_year": a.release_year,
                "total_tracks": a.total_tracks,
                "external_url": a.external_url,
                "image_url": a.image_url or None,
            }
            for a in albums[:6]
        ]
    }


@app.get("/api/albums/{album_id}/tracks")
def api_album_tracks(request: Request, album_id: str) -> dict[str, Any]:
    sp = _get_read_spotify_client(request)
    try:
        tracks = get_album_tracks(sp, album_id)
    except spotipy.SpotifyException as exc:
        raise HTTPException(status_code=502, detail=f"Spotify API error: {exc.msg}")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    items = [
        {
            "id": t.get("id"),
            "name": t.get("name") or "Untitled",
            "uri": t.get("uri"),
            "duration_ms": t.get("duration_ms") or 0,
            "track_number": t.get("track_number") or 0,
            "artists": ", ".join(a.get("name", "") for a in t.get("artists", [])),
        }
        for t in tracks
        if t.get("uri")
    ]
    return {
        "tracks": items,
        "total_duration_ms": sum(i["duration_ms"] for i in items),
    }


@app.post("/api/playlists")
def api_create_playlist(request: Request, body: CreatePlaylistRequest) -> dict[str, Any]:
    session = _get_user_session(request)
    if not session or not session.get("access_token"):
        raise HTTPException(status_code=401, detail="Connect your Spotify account first.")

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

    sp = spotipy.Spotify(auth=session["access_token"])
    try:
        playlist = create_soundtrack_playlist(
            sp=sp,
            name=playlist_name,
            track_uris=valid_uris,
            description=description,
            public=body.public,
            cover_b64=cover_b64,
        )
    except spotipy.SpotifyException as exc:
        if exc.http_status == 401:
            raise HTTPException(status_code=401, detail="Spotify session expired. Please reconnect your account.")
        raise HTTPException(status_code=502, detail=f"Spotify API error: {exc.msg}")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    return {
        "id": playlist.get("id"),
        "name": playlist_name,
        "url": playlist.get("external_urls", {}).get("spotify", ""),
        "track_count": len(valid_uris),
        "cover_uploaded": bool(cover_b64),
        "cover_size_kb": cover_size_kb,
        "cover_error": cover_error,
    }

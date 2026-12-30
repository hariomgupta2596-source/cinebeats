"""Spotify Web API wrapper (Spotipy) for soundtrack search, playlist creation, and cover upload."""

from __future__ import annotations

from dataclasses import dataclass
import os
import spotipy
from spotipy.oauth2 import SpotifyOAuth

REQUIRED_SCOPES = " ".join(
    [
        "playlist-modify-public",
        "playlist-modify-private",
        "ugc-image-upload",
    ]
)

SOUNDTRACK_KEYWORDS = (
    "soundtrack",
    "original motion picture",
    "original score",
    "ost",
    "score",
    "motion picture",
)


@dataclass
class AlbumMatch:
    album_id: str
    name: str
    artists: str
    release_year: str
    total_tracks: int
    external_url: str
    image_url: str = ""


def create_spotify_client(open_browser: bool = True) -> spotipy.Spotify:
    """Authenticate via Spotify OAuth (PKCE/Authorization Code) using .env credentials."""
    client_id = os.getenv("SPOTIPY_CLIENT_ID", "").strip()
    client_secret = os.getenv("SPOTIPY_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv("SPOTIPY_REDIRECT_URI", "http://127.0.0.1:8888/callback").strip()

    if not client_id or not client_secret:
        raise ValueError(
            "Missing SPOTIPY_CLIENT_ID or SPOTIPY_CLIENT_SECRET in your .env file."
        )
    if "localhost" in redirect_uri.lower():
        raise ValueError(
            "Spotify blocks 'localhost' redirect URIs. Use 'http://127.0.0.1:8888/callback' instead."
        )

    auth_manager = SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        scope=REQUIRED_SCOPES,
        open_browser=open_browser,
    )
    # Disable blind retries so 429 QUOTA_EXCEEDED is never retried automatically.
    return spotipy.Spotify(auth_manager=auth_manager, retries=0, status_retries=0, requests_timeout=15)


def _score_album(album: dict, movie_title: str, movie_year: str) -> int:
    name_lower = (album.get("name") or "").lower()
    title_lower = movie_title.lower()
    score = 0

    if title_lower in name_lower:
        score += 10
    if any(kw in name_lower for kw in SOUNDTRACK_KEYWORDS):
        score += 6
    if "original motion picture soundtrack" in name_lower:
        score += 4

    release_date = album.get("release_date") or ""
    if movie_year and release_date.startswith(movie_year):
        score += 3

    # Slightly prefer full albums over singles
    if album.get("album_type") == "album":
        score += 2
    if (album.get("total_tracks") or 0) >= 8:
        score += 2

    return score


def search_soundtrack_albums(
    sp: spotipy.Spotify,
    movie_title: str,
    movie_year: str = "",
    limit: int = 10,
) -> list[AlbumMatch]:
    """Search Spotify for official soundtrack albums matching a movie title."""
    # Personal Tier safe limit (max 10 per search call)
    safe_limit = max(1, min(limit, 10))
    query = f"{movie_title} soundtrack"
    results = sp.search(q=query, type="album", limit=safe_limit)
    items = results.get("albums", {}).get("items", [])

    if not items:
        fallback_query = f"{movie_title} {movie_year}".strip()
        results = sp.search(q=fallback_query, type="album", limit=safe_limit)
        items = results.get("albums", {}).get("items", [])

    ranked = sorted(
        items,
        key=lambda a: _score_album(a, movie_title, movie_year),
        reverse=True,
    )

    matches: list[AlbumMatch] = []
    for album in ranked:
        artists = ", ".join(a.get("name", "") for a in album.get("artists", []))
        release_date = album.get("release_date") or ""
        images = album.get("images") or []
        matches.append(
            AlbumMatch(
                album_id=album["id"],
                name=album.get("name") or "Untitled Album",
                artists=artists or "Unknown Artist",
                release_year=release_date[:4],
                total_tracks=album.get("total_tracks") or 0,
                external_url=album.get("external_urls", {}).get("spotify", ""),
                image_url=images[0]["url"] if images else "",
            )
        )
    return matches


def get_album_tracks(sp: spotipy.Spotify, album_id: str) -> list[dict]:
    """Fetch all tracks for a Spotify album, handling pagination."""
    tracks: list[dict] = []
    page = sp.album_tracks(album_id, limit=50)
    while page:
        tracks.extend(page.get("items", []))
        page = sp.next(page) if page.get("next") else None
    return tracks


def create_soundtrack_playlist(
    sp: spotipy.Spotify,
    name: str,
    track_uris: list[str],
    description: str = "",
    public: bool = False,
    cover_b64: str | None = None,
) -> dict:
    """Create a playlist on the current user's account, add tracks, and upload cover art."""
    # Uses POST /v1/me/playlists (Spotipy 2.26+ replacement for deprecated user_playlist_create)
    playlist = sp.current_user_playlist_create(
        name=name,
        public=public,
        collaborative=False,
        description=description,
    )
    playlist_id = playlist["id"]

    # Spotify allows up to 100 items per POST /v1/playlists/{id}/items request
    for i in range(0, len(track_uris), 100):
        batch = track_uris[i : i + 100]
        if batch:
            sp.playlist_add_items(playlist_id=playlist_id, items=batch)

    if cover_b64:
        sp.playlist_upload_cover_image(playlist_id=playlist_id, image_b64=cover_b64)

    return playlist

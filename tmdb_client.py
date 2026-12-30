"""TMDB API helper to fetch movie metadata and official poster URLs."""

from __future__ import annotations

from dataclasses import dataclass
import os
import requests

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_IMAGE_BASE_URL = "https://image.tmdb.org/t/p/w780"


@dataclass
class MovieInfo:
    movie_id: int
    title: str
    year: str
    overview: str
    poster_url: str | None


def _build_auth(api_key: str) -> tuple[dict[str, str], dict[str, str]]:
    """Support both TMDB v3 API keys and v4 Read Access Tokens (JWT)."""
    token = api_key.strip()
    if token.startswith("eyJ") and token.count(".") >= 2:
        return {"Authorization": f"Bearer {token}"}, {}
    return {}, {"api_key": token}


def search_movie(query: str, api_key: str | None = None, limit: int = 5) -> list[MovieInfo]:
    """Search TMDB for movies matching `query` and return top matches."""
    key = (api_key or os.getenv("TMDB_API_KEY", "")).strip()
    if not key:
        raise ValueError(
            "Missing TMDB_API_KEY. Get one at https://www.themoviedb.org/settings/api "
            "and add it to your .env file."
        )

    headers, params = _build_auth(key)
    params.update({"query": query, "include_adult": "false", "language": "en-US", "page": 1})

    resp = requests.get(
        f"{TMDB_BASE_URL}/search/movie",
        headers=headers,
        params=params,
        timeout=15,
    )
    resp.raise_for_status()
    results = resp.json().get("results", [])[:limit]

    movies: list[MovieInfo] = []
    for item in results:
        release_date = item.get("release_date") or ""
        year = release_date[:4] if len(release_date) >= 4 else ""
        poster_path = item.get("poster_path")
        movies.append(
            MovieInfo(
                movie_id=item["id"],
                title=item.get("title") or query,
                year=year,
                overview=(item.get("overview") or "").strip(),
                poster_url=f"{TMDB_IMAGE_BASE_URL}{poster_path}" if poster_path else None,
            )
        )
    return movies

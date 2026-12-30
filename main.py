"""Interactive CLI for CineBeats (Movie Soundtrack Playlist Generator).

Workflow:
1. User enters a movie name (e.g., "Interstellar")
2. TMDB API fetches movie title, year, and official poster URL
3. Spotify API searches for the official soundtrack album & tracks
4. Pillow compresses poster to JPEG < 256 KB and Base64-encodes it
5. Spotify API creates the playlist, adds tracks, and uploads the cover art
6. Prints the completed Spotify playlist URL
"""

from __future__ import annotations

import os
import sys
from dotenv import load_dotenv

from poster_utils import poster_url_to_base64
from spotify_client import (
    create_spotify_client,
    create_soundtrack_playlist,
    get_album_tracks,
    search_soundtrack_albums,
)
from tmdb_client import search_movie


def _pick_option(prompt: str, count: int) -> int:
    """Prompt the user to pick a 1-based index (defaults to 1 on Enter)."""
    while True:
        raw = input(prompt).strip()
        if not raw:
            return 0
        if raw.isdigit():
            idx = int(raw) - 1
            if 0 <= idx < count:
                return idx
        print(f"Please enter a number between 1 and {count} (or press Enter for 1).")


def _format_duration_ms(total_ms: int) -> str:
    total_sec = total_ms // 1000
    hours, rem = divmod(total_sec, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours:
        return f"{hours} hr {minutes} min"
    return f"{minutes} min {seconds:02d} sec"


def main() -> int:
    load_dotenv()

    # Step 1: User Input
    query = input('Enter a movie name (e.g. "Interstellar"): ').strip()
    if not query:
        print("No movie name entered. Exiting.")
        return 1

    # Step 2: TMDB API Fetch
    print(f"\n[2/6] Searching TMDB for '{query}'...")
    movies = search_movie(query, limit=5)
    if not movies:
        print("No matching movies found on TMDB.")
        return 1

    for i, m in enumerate(movies, start=1):
        year_str = f" ({m.year})" if m.year else ""
        print(f"  {i}. {m.title}{year_str}")

    movie = movies[0] if len(movies) == 1 else movies[_pick_option("Select movie [1]: ", len(movies))]
    movie_label = f"{movie.title} ({movie.year})" if movie.year else movie.title
    print(f"  -> Selected: {movie_label}")

    # Step 3: Spotify Search
    print("\n[3/6] Authenticating with Spotify and searching for soundtrack albums...")
    sp = create_spotify_client()
    albums = search_soundtrack_albums(sp, movie.title, movie.year, limit=10)
    if not albums:
        print("No matching soundtrack albums found on Spotify.")
        return 1

    for i, a in enumerate(albums[:5], start=1):
        year_str = f", {a.release_year}" if a.release_year else ""
        print(f"  {i}. {a.name} — {a.artists} ({a.total_tracks} tracks{year_str})")

    top_albums = albums[:5]
    album = top_albums[0] if len(top_albums) == 1 else top_albums[
        _pick_option("Select soundtrack album [1]: ", len(top_albums))
    ]
    print(f"  -> Selected: {album.name}")

    tracks = get_album_tracks(sp, album.album_id)
    track_uris = [t["uri"] for t in tracks if t.get("uri")]
    total_ms = sum(t.get("duration_ms") or 0 for t in tracks)
    if not track_uris:
        print("The selected album has no playable tracks.")
        return 1

    print(f"  -> Found {len(track_uris)} tracks ({_format_duration_ms(total_ms)}):")
    for t in tracks[:5]:
        print(f"     - {t.get('name', 'Untitled')}")
    if len(tracks) > 5:
        print(f"     ... and {len(tracks) - 5} more")

    # Step 4: Base64 Poster Encoding
    cover_b64: str | None = None
    if movie.poster_url:
        print("\n[4/6] Downloading movie poster and encoding as JPEG (<256 KB Base64)...")
        try:
            cover_b64 = poster_url_to_base64(movie.poster_url)
            size_kb = len(cover_b64.encode("ascii")) / 1024
            print(f"  -> Encoded cover image: {size_kb:.1f} KB (Base64)")
        except Exception as exc:
            print(f"  -> Warning: Could not prepare cover image ({exc}). Continuing without cover.")
    else:
        print("\n[4/6] No poster available on TMDB. Continuing without custom cover.")

    # Step 5: Playlist Creation & Cover Upload
    playlist_name = f"{movie_label} - Official Soundtrack"
    description = f"Soundtrack for {movie_label} • Album: {album.name} ({album.artists})"
    is_public = os.getenv("SPOTIFY_PLAYLIST_PUBLIC", "false").strip().lower() == "true"

    print(f"\n[5/6] Creating Spotify playlist '{playlist_name}'...")
    playlist = create_soundtrack_playlist(
        sp=sp,
        name=playlist_name,
        track_uris=track_uris,
        description=description,
        public=is_public,
        cover_b64=cover_b64,
    )

    # Step 6: Completed Playlist
    playlist_url = playlist.get("external_urls", {}).get("spotify", "")
    print("\n[6/6] Done! Your soundtrack playlist is ready:")
    print(f"  Playlist : {playlist_name}")
    print(f"  Tracks   : {len(track_uris)} ({_format_duration_ms(total_ms)})")
    print(f"  URL      : {playlist_url}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nCancelled by user.")
        raise SystemExit(130)
    except Exception as exc:
        print(f"\nError: {exc}", file=sys.stderr)
        raise SystemExit(1)

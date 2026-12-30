# CineBeats

Enter any movie name (for example, `"Interstellar"`) and automatically create a Spotify playlist with its official soundtrack tracks and movie poster cover art.

## Workflow
1. **User Input** — enter a movie name in the CLI or Google Colab notebook
2. **TMDB API Fetch** — `GET /3/search/movie` retrieves title, year, and poster URL
3. **Spotify Search** — `GET /v1/search` finds the matching soundtrack album and fetches tracks
4. **Base64 Poster Encoding** — Pillow crops/compresses the poster to a square JPEG under **256 KB** (Base64-encoded)
5. **Playlist & Cover Upload** — `POST /v1/me/playlists`, `POST /v1/playlists/{id}/items`, and `PUT /v1/playlists/{id}/images`
6. **Completed Spotify Playlist** — prints the playable playlist link

## Prerequisites
- **Spotify Premium account** (required for Spotify Developer Dashboard Personal Tier apps)
- **Spotify App Credentials** from the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard)
  - Add this exact **Redirect URI** in your app settings (Spotify blocks `localhost`):
    ```
    http://127.0.0.1:8888/callback
    ```
  - Required scopes (handled automatically by the script):
    `playlist-modify-public playlist-modify-private ugc-image-upload`
- **TMDB API Key** (free) from [TMDB API Settings](https://www.themoviedb.org/settings/api) — supports either a v3 API key or v4 Read Access Token.

## Setup (Windows PowerShell)
```powershell
cd C:\hariom\project\cinebeats

# Copy environment template and fill in your credentials
Copy-Item .env.example .env

# Run using the pre-created virtual environment
.\.venv\Scripts\Activate.ps1
python main.py
```

If you need to reinstall dependencies:
```powershell
python -m pip install -r requirements.txt
```

## Google Colab
Open `soundtrack_generator.ipynb` in Google Colab. Set your secrets in Colab’s **Secrets** panel (`SPOTIPY_CLIENT_ID`, `SPOTIPY_CLIENT_SECRET`, `TMDB_API_KEY`) and run each cell in order. When Spotify redirects your browser to `http://127.0.0.1:8888/callback?code=...`, copy that full URL from your browser’s address bar and paste it into the Colab prompt.

## Run Locally (Web App)
```powershell
cd C:\hariom\project\cinebeats
.\.venv\Scripts\uvicorn.exe app:app --host 127.0.0.1 --port 8000 --reload
```
Open `http://127.0.0.1:8000` (register `http://127.0.0.1:8000/api/auth/callback` in your Spotify Developer Dashboard for local web OAuth).

## Using Your Own Spotify Premium Account (No Host Premium Needed)
CineBeats supports **two modes** directly in the web app:
- **View on Spotify (No Premium / No Setup):** Every movie card, spotlight, album card, and the popup modal includes direct **View on Spotify** links to open soundtracks straight in Spotify.
- **Bring Your Own Spotify Premium App (PKCE):** Click **Use Your Premium** → paste **only your own Spotify Client ID** (no Client Secret is requested or stored on CineBeats). Uses **Authorization Code with PKCE (`S256`)** so playlist creation, track search, and poster cover upload run under your own active Spotify Premium subscription and quota.

## Deploy on Vercel
1. Add these **Environment Variables** in Vercel Project Settings:
   - `TMDB_API_KEY`
   - `SPOTIPY_CLIENT_ID`
   - `SPOTIPY_CLIENT_SECRET`
   - `SESSION_SECRET` *(optional random string for signing session cookies)*
2. In your [Spotify Developer Dashboard](https://developer.spotify.com/dashboard), add your deployed **Redirect URI**:
   ```
   https://<your-vercel-domain>/api/auth/callback
   ```
3. Redeploy on Vercel after adding the environment variables.

## Project Structure
```
cinebeats/
├── app.py                        # FastAPI web app & serverless API (Vercel entrypoint)
├── public/index.html             # Single-page web UI (served from Vercel CDN)
├── vercel.json                   # Vercel function configuration
├── main.py                       # Interactive CLI entrypoint
├── tmdb_client.py                # TMDB movie search & poster URL helper
├── spotify_client.py             # Spotipy OAuth, album search, playlist & cover upload
├── poster_utils.py               # Pillow JPEG compression (<256 KB) & Base64 encoding
├── soundtrack_generator.ipynb    # Google Colab notebook version
├── requirements.txt              # Python dependencies
├── .env.example                  # Environment variable template
└── .gitignore
```

## Spotify Personal Tier Compliance
- Built strictly against the [Personal Tier OpenAPI spec](https://developer.spotify.com/reference/web-api/open-api-schema-personal.yaml):
  - `GET /v1/search`, `GET /v1/albums/{id}/tracks`, `GET /v1/me`, `POST /v1/me/playlists`, `POST /v1/playlists/{id}/items`, `PUT /v1/playlists/{id}/images`
- Intended for personal, non-commercial use (app owner + up to 5 users added under **User Management** in the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard)). The app owner must have Spotify Premium. For commercial use or a wider audience, apply at [Spotify Business Tier](https://developer.spotify.com/business/apply).
- Handles `429` safely: never auto-retries `QUOTA_EXCEEDED`, respects short `Retry-After` headers for burst rate limits, and uses a brief in-memory TTL cache to protect shared account quota.
- Stores OAuth access and refresh tokens in HMAC-signed `HttpOnly` cookies, automatically refreshes expired tokens, and prompts re-authorization if refresh fails.
- Follows the [Spotify Developer Terms](https://developer.spotify.com/terms) (minimal caching, never used for ML/AI training) and [Spotify Design Guidelines](https://developer.spotify.com/documentation/design) (Spotify logo attribution).

## Notes
- Built for **Spotipy 2.26+** with `retries=0, status_retries=0` so blind library retries cannot worsen `QUOTA_EXCEEDED`.
- Never commit your `.env` file or `.cache` token file to Git.

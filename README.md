# Media Bot

A Telegram bot that keeps a movie library opened by numeric code, fetches
publicly accessible media from Instagram, TikTok and YouTube, and identifies
songs from lyrics or recordings.

## Features

- Send a code (`101`) to receive the movie. Videos and documents are re-sent by
  Telegram `file_id`, so nothing is uploaded twice.
- `/catalog` with categories and pages, `/search` by title.
- Send a supported link to get the video or photo (up to 50 MB).
- Admin panel: add, edit, delete and find movies, manage categories and admins,
  view statistics.

## Music search

Send `/music`, then type a few lines of lyrics. Voice messages and audio files
are identified at any time. Results come with YouTube, Spotify and Apple Music
links. Only free tools are used.

| You send | How it is found | Works for |
|---|---|---|
| Lyrics, even misspelled | fuzzy match in the bot's lyrics library | songs in the library |
| Lyrics | Wikipedia song articles | some famous lines only |
| A short or phone recording | the bot's own audio fingerprints | tracks an admin added |
| A voice reading or singing words | Whisper on your server, then lyrics search | clear solo voice |
| A full audio file | AcoustID (needs keys) | tracks in AcoustID's database |

**It cannot identify any song in the world.** There is no free database for
that. Humming is not recognized, and choirs or noisy singing transcribe badly.
Details and test results: [docs/MUSIC.md](docs/MUSIC.md).

### Fill the music library

Send `/addsong` (or `/admin` → Music library): title, artist, album, lyrics,
then the audio track. Give lyrics, audio or both. Nine public-domain lyrics are
included. Add only material you are allowed to store.

## Supported links

| Platform | Supported | Not supported |
|---|---|---|
| YouTube | videos, Shorts | playlists, channels, live streams |
| Instagram | posts, reels, photos, carousels | stories, profiles, anything needing a login |
| TikTok | videos, short links | photo slideshows, profiles |

The bot never uses cookies or passwords. Platforms often demand a login,
particularly from server IP addresses, and those downloads fail with a message.
All three platforms restrict automated downloading in their terms: you are
responsible for lawful use. Turn a platform off with `ENABLED_PLATFORMS`.

## Local setup (macOS)

```sh
brew install python@3.12 ffmpeg deno chromaprint
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env          # then set BOT_TOKEN
.venv/bin/alembic upgrade head
.venv/bin/python main.py
```

On Linux install Python 3.12+, FFmpeg and Deno with your package manager.

### Become the owner

1. Send `/id` to the bot.
2. Put the number in `ADMIN_IDS` in `.env` (comma-separated for several owners).
3. Restart the bot, then send `/admin`.

### Add a movie

Send the video or file to the bot and follow the steps: code, title,
description, category, save. Upload only content you are allowed to distribute.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `BOT_TOKEN` | required | From @BotFather |
| `ADMIN_IDS` | empty | Owner Telegram IDs |
| `DATABASE_URL` | `sqlite+aiosqlite:///./data/bot.db` | Set by Compose in production |
| `POSTGRES_PASSWORD` | required for Compose | Letters and digits only (it goes into a URL) |
| `ENABLED_PLATFORMS` | `instagram,tiktok,youtube` | |
| `MAX_FILE_SIZE_MB` | `50` | Capped at 50, Telegram's bot upload limit |
| `MAX_VIDEO_DURATION_SECONDS` | `900` | |
| `DOWNLOAD_TIMEOUT_SECONDS` | `120` | |
| `MAX_CONCURRENT_DOWNLOADS` | `3` | |
| `DOWNLOAD_CACHE_TTL_HOURS` | `24` | Re-use an earlier download of the same link |
| `RATE_LIMIT_MESSAGES` | `20` | Per user, per window. Admins are exempt |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | |
| `LOG_LEVEL` | `INFO` | |
| `WHISPER_MODEL` | `base` | `off`, `tiny`, `base` or `small` (bigger is better and slower). Rebuild the image after changing it |
| `MUSIC_ONLINE_SEARCH` | `true` | `false` sends no lyrics to Wikipedia |
| `MUSIC_CONTACT` | empty | Contact for Wikipedia and MusicBrainz. Without it: about 9 Wikipedia requests a minute, no MusicBrainz |
| `ACOUSTID_APP_KEY` | empty | Full-track identification, non-commercial only |
| `ACOUSTID_USER_KEY` | empty | Required by AcoustID from 1 January 2027 |

## Deploy with Docker

On a server with Docker and the Compose plugin:

```sh
cp .env.example .env     # set BOT_TOKEN, ADMIN_IDS, POSTGRES_PASSWORD
openssl rand -hex 24     # a suitable POSTGRES_PASSWORD
chmod 600 .env
docker compose up -d --build
docker compose logs -f bot
```

The bot uses long polling, so it needs no open port or domain. Migrations run on
every start. Run **one** instance only: Telegram allows one poller per token, and
download locks and rate limits live in memory.

### Server hardening

yt-dlp is limited to three platforms' extractors, but to block any request to
internal addresses, also firewall the containers, for example:

```sh
iptables -I DOCKER-USER -d 169.254.0.0/16 -j REJECT
iptables -I DOCKER-USER -d 10.0.0.0/8 -j REJECT
iptables -I DOCKER-USER -d 192.168.0.0/16 -j REJECT
```

Docker's own networks usually sit in `172.16.0.0/12`; adjust the rules to your
network so the bot can still reach the database.

### Maintenance

Sites change often. When downloads start failing, update yt-dlp:

```sh
docker compose build --no-cache bot && docker compose up -d
```

Back up the database:

```sh
docker compose exec -T db pg_dump -U mediabot mediabot > backup.sql
```

A stored `file_id` works only for the bot that received it. Keep your original
files: switching to a different bot means uploading the library again.

## Development

```sh
.venv/bin/pytest
.venv/bin/alembic revision --autogenerate -m "describe the change"
```

Tests need no network or bot token. The yt-dlp tests use FFmpeg and a local web
server. Set
`TEST_DATABASE_URL` (a throwaway database, its tables are wiped) to run them
against PostgreSQL. Design notes: [architecture](docs/ARCHITECTURE.md),
[database](docs/DATABASE.md).

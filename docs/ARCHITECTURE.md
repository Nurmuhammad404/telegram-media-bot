# Architecture

Status: implemented. Setup and deployment are in the [README](../README.md).
The music search feature is described in [MUSIC.md](MUSIC.md).

## 1. Requirements analysis

Two features share one bot, one user table and one admin system:

| Feature | Nature | Main risk |
|---|---|---|
| Movie library | Database lookup, then re-send by `file_id` | Data integrity, admin authorization |
| Link downloader | Slow, unreliable external I/O | SSRF, resource exhaustion, platform breakage |

### Constraints that shape the design

- **Upload size.** The cloud Bot API lets a bot upload at most 50 MB. Downloads
  above that are rejected unless a self-hosted Bot API server is added
  (limit 2000 MB). Library movies are not affected: the admin uploads them from
  a Telegram client and the bot only stores the `file_id`.
- **`file_id` belongs to one bot.** Moving to a different bot invalidates the
  whole library. Keep the original files, or a private archive channel.
- **No cookies or passwords.** Instagram and YouTube often demand a login,
  especially from data-center IP addresses. Those requests will fail and the
  user gets a clear message. A high success rate cannot be promised.
- **Platform terms.** YouTube, Instagram and TikTok restrict automated
  downloading. The operator is responsible for lawful use, so each platform can
  be switched off with `ENABLED_PLATFORMS`. The library should hold only content
  the operator may distribute.
- **Images.** yt-dlp is mainly a video extractor. Instagram photo posts work by
  saving the post's full-size image; TikTok slideshows are not supported.
- **YouTube runtime.** yt-dlp needs a JavaScript runtime (Deno) and
  `yt-dlp-ejs` for full YouTube support, so the Docker image ships both, plus
  FFmpeg.

## 2. Layers

```mermaid
flowchart TD
    TG[Telegram] --> MW[middlewares<br/>rate limit, user tracking]
    MW --> H[handlers + keyboards]
    H --> S[services]
    S --> R[repositories]
    R --> M[(PostgreSQL / SQLite)]
    S --> D[downloader]
    D --> Y[yt-dlp subprocess]
```

Dependencies point downward only:

- **handlers** know Telegram. They contain no queries and no business rules.
- **services** hold the rules and know nothing about Telegram, so they are
  testable without a bot.
- **repositories** are the only place that writes queries.
- **models** are plain SQLAlchemy 2.0 mappings.

Dependencies are built once in `main.py` and passed in (no global singletons).

## 3. Key decisions

| Decision | Reason |
|---|---|
| Async everywhere (`AsyncSession`, `asyncpg`, `aiosqlite`) | python-telegram-bot is async; a blocking query would stall every user. |
| yt-dlp runs as a **subprocess**, not in a thread | A thread cannot be killed. A process can be terminated on timeout, with its FFmpeg children. |
| Download handler is `block=False`; global concurrent updates stay off | Downloads do not stall other users, and `ConversationHandler` (admin flows) keeps working reliably. |
| Long polling | No public port, domain or TLS needed. |
| In-memory locks and rate limiter | Simple and sufficient for one instance. Running several instances would need Redis and webhooks. |
| Middleware as handlers in negative groups | python-telegram-bot has no middleware API; `ApplicationHandlerStop` blocks a request. |
| Alembic migrations | Run before the bot starts. |

## 4. Message routing

Private chats only. In priority order:

1. Rate limit, then user upsert.
2. An active admin conversation.
3. Commands.
4. Text matching `^[0-9]{1,9}$`: movie code lookup.
5. Text containing a URL: downloader.
6. Anything else: short help message.

Inline buttons use compact callback data (Telegram limit: 64 bytes), for
example `cat:3:2` (category 3, page 2) and `mv:101`. A search query is kept in
`user_data` because it may not fit.

## 5. Download pipeline

```mermaid
flowchart TD
    A[URL in message] --> B{Valid and allowed?}
    B -- no --> X[Explain supported links]
    B -- yes --> E{User already downloading?}
    E -- yes --> W[Ask to wait]
    E -- no --> L[Lock by URL]
    L --> C{Recent success cached?}
    C -- yes --> Z[Re-send by file_id]
    C -- no --> F[Take a global slot]
    F --> G[yt-dlp in a temporary directory]
    G --> H{Within limits?}
    H -- no --> Y[Friendly error]
    H -- yes --> I[Upload, record history]
    I --> J[Delete temporary directory]
```

The temporary directory is removed in every outcome. A second request for the
same URL waits on the lock and then hits the cache. The result is recorded before
the lock is released, and re-sends from the cache never extend its lifetime.

### SSRF and abuse defenses

1. Accept only `http`/`https`, upgraded to `https`; no credentials or custom port.
2. Match the parsed hostname **exactly** against an allowlist (no substring or
   suffix matching).
3. Match the path against known post patterns. Playlists, profiles, stories and
   live streams are rejected.
4. Restrict yt-dlp to the three platforms' extractors, which disables the
   generic extractor, so a redirect cannot make it fetch an arbitrary page.
5. Pass arguments as a list (never through a shell), URL after `--`, with
   `--ignore-config`.
6. Give the subprocess a minimal environment: no `BOT_TOKEN`, no `DATABASE_URL`.
7. Enforce file size, duration, item count (10) and wall-clock limits, and
   re-check the size on disk, since yt-dlp's size filter cannot always know it
   in advance.

These reduce SSRF risk but do not control every address yt-dlp connects to. On
the server, also block the container from reaching private and cloud metadata
address ranges.

## 6. Admin system

- `ADMIN_IDS` lists **owners**. They are synced into the `admins` table at
  startup. An owner removed from the variable is deactivated.
- Owners add and remove ordinary admins from inside the bot.
- Every admin command **and every callback** checks authorization on the server.
  Hiding a button is not protection.
- Non-admins get the same reply as for an unknown command.
- `/admin` opens an inline panel: add, edit, delete, list, search, categories,
  statistics. Adding a movie is a guided conversation: file, code, title,
  description, category, confirm. Deleting asks for confirmation.

## 7. Errors and logging

Services raise typed errors (`MovieNotFound`, `DuplicateCode`, `UnsupportedURL`,
`ContentUnavailable`, `MediaTooLarge`, `DownloadTimeout`, ...). Handlers map each
to a fixed user message. A global error handler logs anything else and replies
with a generic message.

Telegram flood limits (`RetryAfter`) and network errors get bounded retries.
Database connections use `pool_pre_ping`.

The `httpx` logger must be set to `WARNING`: at `INFO` it logs request URLs,
which contain the bot token.

## 8. Project structure

```text
.
├── main.py                      entry point
├── bot/
│   ├── app.py                   composition root
│   ├── config.py                validated settings from the environment
│   ├── context.py               dependencies available to handlers
│   ├── handlers/                registry, common, movies, catalog, downloads, errors
│   │   └── admin/               auth, panel, flows (conversations), views
│   ├── keyboards/
│   ├── middlewares/             rate_limit, user_tracking
│   ├── services/                movies, categories, admins, users, stats, pagination
│   │   └── downloader/          url_validator, extractor, manager, history
│   ├── database/                session, migrations/
│   │   └── repositories/
│   ├── models/                  see DATABASE.md
│   └── utils/                   errors, logging, text
├── tests/                       database, services, handlers, real yt-dlp pipeline
├── Dockerfile
└── docker-compose.yml
```

## 9. Decisions taken on open questions

All three platforms are enabled (each can be switched off), downloads are limited
to 50 MB without a self-hosted Bot API server, and the interface is English.

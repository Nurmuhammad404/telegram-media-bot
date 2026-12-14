# Database design

SQLAlchemy 2.0 models, Alembic migrations, PostgreSQL in production, SQLite for
local development.

```mermaid
erDiagram
    admins ||--o{ admins : adds
    admins ||--o{ movies : uploads
    categories ||--o{ movies : groups
    users ||--o{ download_history : requests
```

Conventions: integer surrogate keys (SQLite only auto-increments `INTEGER`),
`BIGINT` for Telegram IDs and byte sizes, UTC timestamps, enum values stored as
strings with `CHECK` constraints.

## users

| Column | Type | Rules |
|---|---|---|
| id | int | PK |
| telegram_id | bigint | unique, not null |
| username | varchar(32) | null |
| first_name | varchar(128) | not null |
| language_code | varchar(16) | null |
| movie_requests_count | int | not null, default 0 |
| downloads_count | int | not null, default 0 |
| created_at | timestamptz | not null |
| last_seen_at | timestamptz | not null |

## admins

| Column | Type | Rules |
|---|---|---|
| id | int | PK |
| telegram_id | bigint | unique, not null |
| role | varchar(16) | `owner` or `admin` |
| is_active | bool | not null, default true |
| added_by_id | int | FK admins.id, null |
| created_at | timestamptz | not null |

Not a foreign key to `users`: an admin can be added before they have started the
bot. Admins are deactivated, not deleted, so upload attribution survives.

## categories

| Column | Type | Rules |
|---|---|---|
| id | int | PK |
| name | varchar(64) | not null |
| name_normalized | text | unique, not null |
| created_at | timestamptz | not null |

## movies

| Column | Type | Rules |
|---|---|---|
| id | int | PK |
| code | int | unique, not null, 1 to 999999999 |
| title | varchar(200) | not null |
| title_normalized | text | not null |
| description | text | null, max 700 characters |
| category_id | int | FK categories.id, `ON DELETE SET NULL`, indexed |
| file_id | text | not null |
| file_unique_id | varchar(64) | unique, not null |
| file_type | varchar(16) | `video` or `document` |
| file_size | bigint | null |
| views_count | int | not null, default 0 |
| added_by_id | int | FK admins.id, null |
| created_at | timestamptz | not null (upload date) |
| updated_at | timestamptz | not null |

- The unique constraint on `code` is what guarantees uniqueness, including when
  two admins save at the same moment.
- `file_unique_id` stops the same file being added twice.
- `*_normalized` holds `str.casefold()` of the value. SQLite only ignores case
  for ASCII, so this keeps search and duplicate checks correct for other
  alphabets on both databases.
- The description limit keeps title, code and description within Telegram's
  1024-character caption.
- Deleting a movie removes the row and frees its code.

## download_history

| Column | Type | Rules |
|---|---|---|
| id | int | PK |
| user_id | int | FK users.id, `ON DELETE CASCADE` |
| platform | varchar(16) | `instagram`, `tiktok`, `youtube` |
| url | varchar(2048) | normalized, tracking parameters removed |
| url_hash | char(64) | SHA-256 of `url` |
| status | varchar(16) | `pending`, `success`, `failed` |
| from_cache | bool | not null; true when re-sent from an earlier row |
| error_code | varchar(32) | null |
| media | json | null; list of `{file_id, type, size}` |
| total_size | bigint | null |
| created_at | timestamptz | not null |
| finished_at | timestamptz | null |

Indexes: `(url_hash, status, created_at)` for the cache, `(user_id, created_at)`
for per-user history, `(created_at)` for statistics.

- `media` is a list because one post can contain several items.
- A successful row with `from_cache = false` serves as a cache for
  `DOWNLOAD_CACHE_TTL_HOURS`. Re-sends are excluded so they cannot extend it:
  otherwise content later made private would keep being re-sent.
- Rows left `pending` by a crash are marked `failed` at startup.

## songs and audio_hashes (music search)

`songs`: id, title, artist, album (null), `song_key` (unique, normalized artist
and title), lyrics (null, never shown to users), hash_count, added_by_id (FK
admins, null), created_at.

`audio_hashes`: id, song_id (FK songs, `ON DELETE CASCADE`, indexed), hash
(indexed), offset. One row per acoustic landmark, about 100-135 rows per second
of audio.

Migration `0002` also inserts the public-domain lyrics.

## Statistics

Totals of users, movies, categories and downloads by status and platform come
from `COUNT` queries. Popular movies come from `movies.views_count`. No separate
statistics table is needed at this size.

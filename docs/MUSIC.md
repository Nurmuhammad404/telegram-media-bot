# Music search

A third feature, independent of the movie library and the link downloader.

## What is reused

Layering (handlers → services → repositories → models), `Database`, Alembic,
admin authorization, the admin conversation, rate limiting, typed errors, the
global error handler, FFmpeg, and `httpx` (already installed with
python-telegram-bot). Nothing in the movie or downloader services is used or
changed by the music logic.

## What free technology can and cannot do

| Need | Chosen | Real limit |
|---|---|---|
| Lyrics, misspelled or partial | RapidFuzz over a **local lyrics library** | Finds only songs that are in the library |
| Lyrics of songs not in the library | **Wikipedia** search restricted to song articles | Only famous lines that the article happens to quote |
| Recognize a short or phone recording | **Own landmark fingerprinting** (Shazam-style, numpy/scipy) | Only tracks an admin has added |
| Identify a full audio file | **Chromaprint + AcoustID** | Full tracks only, not snippets; non-commercial; needs two keys |
| Voice message of someone singing or quoting | **Whisper**, run locally, then lyrics search | Needs a clear single voice; melody is ignored |
| Album and store link | **Apple iTunes Search API** | About 20 calls a minute |
| Album fallback | **MusicBrainz** | 1 request a second; requires contact details |
| Listening links | YouTube and Spotify **search links** | Opens a search, not a specific video |

There is **no free, legal, complete lyrics database**. Lyrics search therefore
cannot identify an arbitrary line of an arbitrary song. Humming cannot be
identified at all.

### Considered and rejected

- **YouTube Data API**: the free allowance is about 100 searches a day, needs a
  Google Cloud key, and a search link needs neither.
- **LRCLIB**: searches titles, not lyric text (tested), and its lyrics are
  user uploads of copyrighted text.
- **Genius API**: its terms could not be read during this work, so it is not
  used.
- **Deezer API**: requires approval of each application.
- **Unofficial Shazam clients**: they use a private API without permission.
- **Lyrics websites**: no scraping.
- **AudD, ACRCloud** and similar: paid.

## Costs

No service used here charges money. The costs are your own server's: Whisper
adds about 150 MB to the image and needs roughly 500 MB of memory while running,
and each four-minute reference track takes tens of thousands of database rows.

**AcoustID** is free for non-commercial use only. From 1 January 2027 a lookup
needs a user key as well as an application key. A commercial bot must leave it
off.

## Terms and privacy

- Stored lyrics are used only for matching and are never shown to users. The
  bot ships with a few public-domain lyrics. Admins may add only text they are
  allowed to store.
- Text searched online is sent to Wikipedia. Apple and MusicBrainz receive only
  song titles and artists.
- Recordings are processed on your server and deleted. AcoustID, if enabled,
  receives a fingerprint and duration, not audio.
- Wikipedia text is CC BY-SA; results link to the article.

## Design

```mermaid
flowchart TD
    T[Text after /music] --> L[Local lyrics library]
    L -- weak or none --> W[Wikipedia]
    A[Voice or audio] --> F[Local fingerprints]
    F -- no match, full track --> C[AcoustID]
    F -- no match, short clip --> S[Whisper]
    S --> L
    L --> M[matcher: rank, merge]
    W --> M
    C --> M
    F --> M
    M --> E[metadata: album, links]
```

```text
bot/services/music_service/
    lyrics_search.py       local fuzzy search and Wikipedia
    audio_recognition.py   decoding, fingerprint matching, AcoustID
    fingerprint.py         the landmark algorithm
    transcription.py       local Whisper
    music_metadata.py      Apple, MusicBrainz, listening links
    music_matcher.py       orchestration and ranking
    library.py             admin management of reference songs
bot/handlers/music/        user and admin handlers
bot/models/song.py         songs, audio_hashes
```

A **song** in the library has a title, artist, optional album, and lyrics, a
fingerprint, or both.

## Test results

Automated tests cover lyrics matching, ranking, the online clients (with a fake
transport), fingerprinting through real FFmpeg encoding, hostile uploads and the
chat flows.

Measured by hand in December 2026:

**Fingerprinting**: three real recordings indexed, a fourth left out, four
random clips of each per row (20 clips per row, 16 of them from indexed tracks).

| Clip condition | 5 s | 10 s |
|---|---|---|
| Clean, or 24 kbit/s Opus | 12/12 | 12/12 |
| Noise at 10 dB SNR | 12/12 | 12/12 |
| Noise as loud as the music | 6/12 | 10/12 |
| Narrow band, echo, quiet (phone-like) | 11/12 | 12/12 |

No clip was matched to the wrong track, and no clip of the unindexed track was
matched. These are simulated conditions and a tiny library: a real phone
recording through the air has not been tested.

**Lyrics online**: correct top result for lines from The Sound of Silence,
Yesterday and Firework. A badly misspelled line gave the right song as a weak
guess. Nonsense gave no result. Lines that no article quotes are not found.

**Whisper (`base`)**: three lines spoken by a text-to-speech voice were exact,
and instrumental music gave no words. Of four real "Amazing Grace" recordings
from Wikimedia Commons, only the clear solo jazz vocal was transcribed usably;
the other three produced nonsense.

**AcoustID**: the request and reply handling is tested against the documented
format, and the live server's error reply was checked. **No real match has been
made**, because that needs registered keys.

**MusicBrainz**: one live search request succeeded; the album fallback is tested
only against a fake reply, since live use needs `MUSIC_CONTACT`.

## Turning on AcoustID

1. Sign in at https://acoustid.org, register an application and copy its key to
   `ACOUSTID_APP_KEY`.
2. Copy your user API key to `ACOUSTID_USER_KEY` (required from 2027).
3. Restart, then send a full song as an audio file.

## Extending

A new source is a class that returns `Candidate` objects, called from
`music_matcher.py`. The fingerprint store is fine for hundreds or a few thousand
tracks; beyond that, move it to a dedicated index. Lyrics matching loads every
stored lyric per search, which suits a few thousand songs.

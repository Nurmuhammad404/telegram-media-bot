"""Landmark audio fingerprinting (A. Wang, "An Industrial-Strength Audio Search
Algorithm", 2003).

A recording is reduced to the loudest points of its spectrogram. Pairs of nearby
points become hashes. A clip belongs to a song when many of its hashes occur in
the song at one consistent time shift, which survives noise and lossy codecs.
It does not survive a changed speed or pitch, and it cannot recognize a cover,
singing or humming.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.ndimage import maximum_filter

SAMPLE_RATE = 11_025
_WINDOW = 1024
_HOP = 256
_LOW_BIN, _HIGH_BIN = 4, 512
_NEIGHBORHOOD = (21, 21)  # time frames x frequency bins
_PEAKS_PER_SECOND = 30
_FAN_OUT = 5
_MAX_TIME_GAP = 200  # frames; must fit in 8 bits
_MAX_BIN_GAP = 100

MIN_ALIGNED = 20
_MIN_SHARE = 0.01  # of the clip's hashes
_MARGIN = 2.0  # over the runner-up

Hashes = list[tuple[int, int]]  # (hash, time frame)


def fingerprint(samples: np.ndarray) -> Hashes:
    """Hashes of mono audio sampled at SAMPLE_RATE."""
    if len(samples) < _WINDOW * 4 or np.abs(samples).max() < 1e-3:
        return []
    frames = sliding_window_view(samples, _WINDOW)[::_HOP]
    window = np.hanning(_WINDOW).astype(np.float32)
    spectrum = np.empty((len(frames), _HIGH_BIN - _LOW_BIN), dtype=np.float32)
    for start in range(0, len(frames), 2000):  # bounds memory on long tracks
        block = frames[start : start + 2000] * window
        spectrum[start : start + 2000] = np.abs(np.fft.rfft(block, axis=1))[:, _LOW_BIN:_HIGH_BIN]
    np.log(spectrum + 1e-6, out=spectrum)

    floor = max(float(np.median(spectrum)) + 1.0, float(spectrum.max()) - 9.0)
    is_peak = (maximum_filter(spectrum, size=_NEIGHBORHOOD) == spectrum) & (spectrum > floor)
    times, bins = np.nonzero(is_peak)
    times, bins = _thin(times, bins, spectrum[times, bins])

    hashes: Hashes = []
    peaks = list(zip(times.tolist(), (bins + _LOW_BIN).tolist(), strict=True))
    for index, (time, frequency) in enumerate(peaks):
        paired = 0
        for other_time, other_frequency in peaks[index + 1 :]:
            gap = other_time - time
            if gap > _MAX_TIME_GAP:
                break
            if gap > 0 and abs(other_frequency - frequency) <= _MAX_BIN_GAP:
                hashes.append(((frequency << 17) | (other_frequency << 8) | gap, time))
                paired += 1
                if paired == _FAN_OUT:
                    break
    return hashes


def _thin(
    times: np.ndarray, bins: np.ndarray, strengths: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Keep the strongest peaks of each second, in time order."""
    second = times // (SAMPLE_RATE // _HOP)
    order = np.lexsort((-strengths, second))
    _, first, count = np.unique(second[order], return_index=True, return_counts=True)
    rank = np.arange(len(order)) - np.repeat(first, count)
    keep = np.sort(order[rank < _PEAKS_PER_SECOND])  # nonzero() order is by time
    return times[keep], bins[keep]


@dataclass(frozen=True)
class Match:
    song_id: int
    aligned: int  # hashes agreeing on one time shift


def best_match(query: Hashes, rows: list[tuple[int, int, int]]) -> Match | None:
    """Pick the song the query came from, or None when the evidence is weak.

    `rows` are (hash, song_id, offset) from the reference library.
    """
    times: dict[int, list[int]] = defaultdict(list)
    for value, time in query:
        times[value].append(time)

    votes: Counter[tuple[int, int]] = Counter()
    for value, song_id, offset in rows:
        for time in times.get(value, ()):
            votes[song_id, offset - time] += 1

    best: dict[int, int] = defaultdict(int)
    for (song_id, shift), count in votes.items():
        # Frame rounding can split one alignment across two neighbors.
        best[song_id] = max(best[song_id], count + votes.get((song_id, shift + 1), 0))
    if not best:
        return None

    ranked = sorted(best.items(), key=lambda item: -item[1])
    song_id, aligned = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else 0
    if aligned < max(MIN_ALIGNED, _MIN_SHARE * len(query)) or aligned < _MARGIN * runner_up:
        return None
    return Match(song_id, aligned)

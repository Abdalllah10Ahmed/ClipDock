"""Choosing between the streams a site offers."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from .models import (
    AudioTrackInfo,
    PlaylistQuality,
    StreamPreference,
    SubtitleTrackInfo,
    VideoCodecFamily,
    VideoQuality,
    codec_family_of,
)
from .photos import allowed_by

_VIDEO_EXTENSIONS = {"mp4", "m4v", "webm", "mkv", "mov", "qt", "flv", "f4v", "avi", "wmv", "mpg", "mpeg", "ts", "ogv", "3gp", "unknown_video"}
_NAMED_HEIGHTS = {"sd": 480, "hd": 720, "fullhd": 1080, "uhd": 2160, "4k": 2160}
_NAMES = {"sd": "Standard quality", "hd": "HD", "fullhd": "Full HD", "uhd": "4K", "4k": "4K"}
_CLEAN = ("no_watermark", "no-watermark", "nowatermark", "nowm", "without watermark", "without_watermark")


def number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result >= 0 else None


def _codec(fmt: dict[str, Any], kind: str) -> str:
    """The codec, "none" when the stream is absent, "" when not stated."""

    value = fmt.get(kind)
    return "" if value is None else str(value).strip().lower()


def carries_video(fmt: dict[str, Any]) -> bool:
    vcodec = _codec(fmt, "vcodec")
    if vcodec:
        return vcodec != "none"
    # Not stated.  Sites that say nothing serve ordinary files, so the
    # extension decides; audio-only and image formats are ruled out by it.
    if _codec(fmt, "acodec") not in {"", "none"} and not fmt.get("height"):
        return False
    return str(fmt.get("ext") or "").lower() in _VIDEO_EXTENSIONS


def carries_audio(fmt: dict[str, Any]) -> bool:
    acodec = _codec(fmt, "acodec")
    if acodec:
        return acodec != "none"
    if _codec(fmt, "vcodec") == "none":
        # Said to have no picture, so sound is all it can be.
        return not is_storyboard(fmt)
    # A single file with nothing stated almost always has its sound in it.
    return carries_video(fmt) or str(fmt.get("ext") or "").lower() in {"mp3", "m4a", "aac", "ogg", "opus", "wav", "flac"}


def is_storyboard(fmt: dict[str, Any]) -> bool:
    return fmt.get("ext") == "mhtml" or "storyboard" in str(fmt.get("format_note") or "").lower()


def is_portrait(fmt: dict[str, Any]) -> bool:
    return 0 < (number(fmt.get("width")) or 0) < (number(fmt.get("height")) or 0)


def height_of(fmt: dict[str, Any]) -> int:
    """The number people know a video by, or 0 when nothing states it.

    That is the shorter side: a 1080 by 1920 phone video is "1080p" too.
    """

    height = number(fmt.get("width") if is_portrait(fmt) else fmt.get("height"))
    if height:
        return int(round(height))
    # Failing that, the file's own name: ".../clip_1080p.mp4".
    filename = str(fmt.get("url") or "").split("?", 1)[0].rsplit("/", 1)[-1]
    for text in (*(fmt.get(key) for key in ("format_note", "resolution", "format_id", "format")), filename):
        match = re.search(r"(?<![\d.])(\d{3,4})p(?![a-z])", str(text or "").lower())
        if match and 100 <= int(match.group(1)) <= 4320:
            return int(match.group(1))
    return _NAMED_HEIGHTS.get(str(fmt.get("format_id") or "").lower(), 0)


def frame_rate(fmt: dict[str, Any]) -> float | None:
    fps = number(fmt.get("fps"))
    if fps:
        return fps
    match = re.search(r"(\d{2,3}(?:\.\d+)?)\s*fps", str(fmt.get("format_note") or ""), re.IGNORECASE)
    return number(match.group(1)) if match else None


def size_of(fmt: dict[str, Any], duration: float | None) -> int | None:
    for key in ("filesize", "filesize_approx"):
        size = number(fmt.get(key))
        if size:
            return int(size)
    bitrate = number(fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr"))
    return int(duration * bitrate * 1000 / 8) if bitrate and duration else None


def is_watermarked(fmt: dict[str, Any]) -> bool:
    text = " ".join(str(fmt.get(key) or "") for key in ("format_id", "format", "format_note")).lower()
    return "watermark" in text and not any(marker in text for marker in _CLEAN)


def _looks_right(fmt: dict[str, Any]) -> bool:
    """HDR looks grey on ordinary screens, which is most of them."""

    return str(fmt.get("dynamic_range") or "SDR") == "SDR"


def _playability(fmt: dict[str, Any]) -> int:
    """2 plays anywhere, 1 on current systems, 0 needs an add-on in Windows."""

    vcodec = _codec(fmt, "vcodec")
    if vcodec.startswith(("hev", "hvc", "h265", "bytevc", "dvh")):
        return 0
    return 1 if codec_family_of(vcodec) in {VideoCodecFamily.VP9, VideoCodecFamily.AV1} else 2


def _sound_rank(fmt: dict[str, Any]) -> tuple[Any, ...]:
    """Which sound to prefer: the original language, stereo AAC, then the best.

    Surround sound needs a codec that many players, and new Windows, do not have.
    """

    kind, acodec = f"{fmt.get('format_id')} {fmt.get('format_note')}".lower(), _codec(fmt, "acodec")
    preference = fmt.get("language_preference")
    return (
        preference if isinstance(preference, (int, float)) else -1, "drc" not in kind, (number(fmt.get("audio_channels")) or 2) <= 2,
        str(fmt.get("ext")) in {"m4a", "mp4"} and (not acodec or acodec.startswith(("mp4a", "aac"))),
        number(fmt.get("quality")) or 0.0, number(fmt.get("abr") or fmt.get("tbr")) or 0.0,
    )


def _sounds(formats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [fmt for fmt in formats if isinstance(fmt, dict) and fmt.get("format_id") and not carries_video(fmt) and carries_audio(fmt) and not is_storyboard(fmt)]


def best_sound(formats: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The sound that belongs to a video whose picture comes on its own."""

    # yt-dlp lists the better ones last, which settles a draw.
    return max(enumerate(_sounds(formats)), key=lambda item: (_sound_rank(item[1]), item[0]), default=(0, None))[1]


def build_qualities(formats: list[dict[str, Any]], duration: float | None = None) -> list[VideoQuality]:
    """One entry per resolution and frame rate, best first."""

    formats = [fmt for fmt in formats if isinstance(fmt, dict) and fmt.get("format_id") and not is_storyboard(fmt)]
    # Some posts have sound only inside their ready-made files.  Offering their
    # silent streams would save a video without sound.
    videos = [fmt for fmt in formats if carries_video(fmt)]
    if not any(carries_audio(fmt) and not carries_video(fmt) for fmt in formats) and any(carries_audio(fmt) for fmt in videos):
        formats = [fmt for fmt in videos if carries_audio(fmt)]
    sound = best_sound(formats)
    audio_size = size_of(sound, duration) if sound else None
    groups: dict[tuple[int, float], list[tuple[int, dict[str, Any]]]] = {}
    for position, fmt in enumerate(formats):
        if carries_video(fmt):
            key = (height_of(fmt), round(frame_rate(fmt) or 0.0, 3))
            groups.setdefault(key, []).append((position, fmt))
    # Streams without a stated size only get a row when none has one: next to
    # real resolutions, a second "HD" is just confusing.
    if any(number(fmt.get("height")) for group in groups.values() for _, fmt in group):
        groups = {key: group for key, group in groups.items() if any(number(fmt.get("height")) for _, fmt in group)}
    elif any(height for height, _ in groups):
        groups = {key: group for key, group in groups.items() if key[0]}

    def total(fmt: dict[str, Any]) -> int | None:
        size = size_of(fmt, duration)
        return size + audio_size if size and audio_size and not carries_audio(fmt) else size

    def rank(entry: tuple[int, dict[str, Any]]) -> tuple[Any, ...]:
        position, fmt = entry
        return (
            not is_watermarked(fmt), _looks_right(fmt), _playability(fmt), number(fmt.get("quality")) or -1.0,
            number(fmt.get("tbr") or fmt.get("vbr")) or 0.0, size_of(fmt, None) or 0, carries_audio(fmt), position,
        )

    result = []
    for (height, fps), group in groups.items():
        _, best = max(group, key=rank)
        best_id = str(best["format_id"])
        name = "" if number(best.get("height")) else _NAMES.get(best_id.lower(), "")
        quality = VideoQuality(
            format_id=best_id,
            height=height,
            fps=fps or None,
            has_audio=carries_audio(best),
            width=int(number(best.get("width")) or 0) or None,
            extension=str(best.get("ext") or "") or None,
            estimated_size_bytes=total(best),
            exact_size=bool(number(best.get("filesize")) and (carries_audio(best) or sound is None or number(sound.get("filesize")))),
            name=name or ("" if height else "Original quality"),
            needs_addon=_playability(best) == 0,
            portrait=is_portrait(best),
            lean_format_id=_leanest(best, [fmt for _, fmt in group], duration),
            sound_id="" if carries_audio(best) or sound is None else str(sound["format_id"]),
        )
        leaner = [
            (size, str(fmt["format_id"]))
            for _, fmt in group
            if fmt is not best
            and str(fmt.get("ext")) in {"mp4", "m4v"}
            and codec_family_of(_codec(fmt, "vcodec")) is VideoCodecFamily.H264
            and not is_watermarked(fmt)
            and (size := total(fmt))
            and quality.estimated_size_bytes
            and size < quality.estimated_size_bytes
        ]
        if leaner:
            size, format_id = min(leaner)
            quality = replace(quality, smaller_format_id=format_id, smaller_size_bytes=size)
        result.append(quality)
    return sorted(result, key=lambda item: item.sort_key, reverse=True)


def _leanest(best: dict[str, Any], group: list[dict[str, Any]], duration: float | None) -> str:
    """The newer codecs need half the bytes for the same picture."""

    size = size_of(best, duration)
    rivals = [
        (weight, str(fmt["format_id"]))
        for fmt in group
        if codec_family_of(_codec(fmt, "vcodec")) in {VideoCodecFamily.VP9, VideoCodecFamily.AV1}
        and _looks_right(fmt) and carries_audio(fmt) == carries_audio(best) and not is_watermarked(fmt)
        and (weight := size_of(fmt, duration)) and size and weight < size * 0.8
    ]
    return min(rivals)[1] if rivals else ""


def nearest_quality(qualities: tuple[VideoQuality, ...], target: PlaylistQuality) -> VideoQuality | None:
    """The closest quality that is not above the one asked for."""

    if not qualities:
        return None
    qualities = tuple(quality for quality in qualities if not quality.needs_addon) or qualities
    limit = (target.height, target.fps + 0.05 if target.fps else float("inf"))
    fitting = [quality for quality in qualities if quality.sort_key <= limit]
    if fitting:
        return max(fitting, key=lambda item: item.sort_key)
    return min(qualities, key=lambda item: item.sort_key)


def subtitle_tracks(raw: dict[str, Any]) -> tuple[SubtitleTrackInfo, ...]:
    tracks = []
    for container, automatic in (("subtitles", False), ("automatic_captions", True)):
        for code, entries in (raw.get(container) or {}).items():
            # YouTube lists a live chat replay as if it were a subtitle.
            if not code or not entries or code == "live_chat":
                continue
            name = next((str(entry["name"]) for entry in entries if isinstance(entry, dict) and entry.get("name")), code)
            tracks.append(SubtitleTrackInfo(str(code), name, automatic))
    return tuple(tracks)


def audio_tracks(formats: list[dict[str, Any]]) -> tuple[AudioTrackInfo, ...]:
    """Audio-only streams, one per language, best quality of each."""

    best: dict[str, AudioTrackInfo] = {}
    for fmt in sorted(reversed(_sounds(formats)), key=_sound_rank, reverse=True):
        language = str(fmt.get("language") or "").strip()
        note = str(fmt.get("format_note") or "").strip()
        track = AudioTrackInfo(
            format_id=str(fmt.get("format_id") or ""),
            language_code=language,
            language_name=language or note or "Default audio",
            note=note,
            abr=number(fmt.get("abr") or fmt.get("tbr")),
            ext=str(fmt.get("ext") or ""),
            acodec=_codec(fmt, "acodec"),
            filesize=size_of(fmt, None),
        )
        best.setdefault(language, track)
    return tuple(sorted(best.values(), key=lambda track: (not track.language_code, track.language_code)))


def largest_thumbnail(raw: dict[str, Any]) -> str | None:
    thumbnails = [item for item in raw.get("thumbnails") or [] if isinstance(item, dict) and item.get("url")]
    if not thumbnails:
        return str(raw["thumbnail"]) if raw.get("thumbnail") else None

    def rank(entry: tuple[int, dict[str, Any]]) -> tuple[bool, float, float, int, int]:
        position, item = entry
        area = (number(item.get("width")) or 0) * (number(item.get("height")) or 0)
        whole, limit = allowed_by(str(item["url"]))
        return whole, area, number(item.get("preference")) or 0, limit, position

    return str(max(enumerate(thumbnails), key=rank)[1]["url"])


def sound_selector(track: str = "", sound: str = "") -> str:
    """The same for sound alone."""

    return "/".join(dict.fromkeys(part for part in (track, sound, "ba[ext=m4a][audio_channels<=?2]", "ba[ext=m4a]", "ba", "b") if part))


def video_selector(quality: VideoQuality, preference: StreamPreference, *, audio_track: str = "", keep_original: bool = True, lean: bool = False) -> str:
    """The yt-dlp format expression for one video.

    The last part is a safety net: format numbers can change between reading
    the page and saving the file, and the same height is what was asked for.
    """

    chosen = lean and quality.lean_format_id or quality.for_preference(preference)
    limit = f"[{'width' if quality.portrait else 'height'}<={quality.height}]" if quality.height else ""
    net = f"bv*{limit}+ba/b{limit}/b"
    sounds = [sound for sound in (quality.sound_id, "ba[ext=m4a][audio_channels<=?2]", "ba[ext=m4a]", "ba") if sound]
    if audio_track and keep_original and not quality.has_audio:
        # Two sound tracks need this grouped form; yt-dlp drops the second one
        # from a plain "video+first+second".
        both = "/".join(f"({chosen}+{sound})+({chosen}+{audio_track})" for sound in sounds)
        return f"{both}/{chosen}+{audio_track}/{chosen}+ba/{net}"
    if audio_track:
        return f"{chosen}+{audio_track}/{chosen}+ba/{chosen}/{net}"
    if quality.has_audio:
        return f"{chosen}/{net}"
    return "/".join([*(f"{chosen}+{sound}" for sound in sounds), chosen, net])

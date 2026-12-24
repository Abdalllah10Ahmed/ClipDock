"""Plain data shared by the engine, the download list and the window."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable

AUDIO_BITRATES = (128, 192, 256, 320)

# Offered for playlists and batches, whose videos are not read in advance.
# Each video uses the nearest height it really has.
COMMON_HEIGHTS = (2160, 1440, 1080, 720, 480, 360)

# Some videos advertise more than a hundred machine-translated tracks.
MAX_SUBTITLE_LANGUAGES = 25


def format_size(size_bytes: int | float | None) -> str:
    """A compact file size, such as "12.4 MB"."""

    try:
        value = float(size_bytes or 0)
    except (TypeError, ValueError):
        return "size unavailable"
    if value <= 0:
        return "size unavailable"
    for unit, divisor in (("TB", 1024**4), ("GB", 1024**3), ("MB", 1024**2), ("KB", 1024)):
        if value >= divisor:
            amount = f"{value / divisor:.1f}".rstrip("0").rstrip(".")
            return f"{amount} {unit}"
    return f"{int(value)} B"


def format_duration(seconds: float | None) -> str:
    """Minutes and seconds, with hours only when there are any."""

    if seconds is None or seconds < 0:
        return ""
    hours, remainder = divmod(int(seconds), 3600)
    minutes, rest = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{rest:02d}" if hours else f"{minutes}:{rest:02d}"


def parse_timestamp(text: str) -> float | None:
    """Read "1:20", "01:02:45" or "80" as seconds.  None if it is neither."""

    parts = str(text or "").strip().split(":")
    if not 1 <= len(parts) <= 3:
        return None
    total = 0.0
    for position, part in enumerate(parts):
        part = part.strip()
        try:
            value = float(part) if position == len(parts) - 1 else int(part)
        except ValueError:
            return None
        if value < 0 or (position > 0 and value >= 60):
            return None
        total = total * 60 + value
    return total


class DownloadMode(str, Enum):
    VIDEO = "video"
    AUDIO = "audio"
    PHOTOS = "photos"
    THUMBNAIL = "thumbnail"
    SUBTITLES = "subtitles"
    PLAYLIST = "playlist"
    QUEUE = "queue"


class SubtitleFormat(str, Enum):
    SRT = "srt"
    VTT = "vtt"

    @property
    def extension(self) -> str:
        return f".{self.value}"


class SubtitleSource(str, Enum):
    MANUAL = "manual"
    AUTO = "auto"


class PhotoFormat(str, Enum):
    """What a picture is saved as."""

    ORIGINAL = "original"  # the site's own file, byte for byte
    JPG = "jpg"
    PNG = "png"


class PlaylistMedia(str, Enum):
    """What a playlist saves for each of its videos."""

    VIDEO = "video"
    AUDIO = "audio"
    SUBTITLES = "subtitles"

    @property
    def mode(self) -> DownloadMode:
        return DownloadMode(self.value)


class StreamPreference(str, Enum):
    """Which stream to take when several share a resolution."""

    QUALITY = "quality"
    SMALLER_FILE = "smaller_file"


class VideoCodecFamily(str, Enum):
    H264 = "h264"
    VP9 = "vp9"
    AV1 = "av1"
    OTHER = "other"


def codec_family_of(vcodec: str | None) -> VideoCodecFamily:
    value = (vcodec or "").strip().lower()
    if value.startswith(("avc", "h264")):
        return VideoCodecFamily.H264
    if value.startswith(("vp9", "vp09")):
        return VideoCodecFamily.VP9
    if value.startswith(("av01", "av1")):
        return VideoCodecFamily.AV1
    return VideoCodecFamily.OTHER


def estimate_audio_size_bytes(duration: float | None, bitrate: float | None) -> int | None:
    """Size of a constant-bitrate file, or None when either value is unknown."""

    if not duration or not bitrate or duration <= 0 or bitrate <= 0:
        return None
    return int(float(duration) * float(bitrate) * 1000 / 8)


@dataclass(frozen=True)
class Trim:
    """The part of a video to keep.  ``end`` of None means "to the end"."""

    start: float = 0.0
    end: float | None = None

    @property
    def label(self) -> str:
        """The range as it appears in a filename; Windows does not allow colons."""

        def stamp(seconds: float) -> str:
            hours, remainder = divmod(int(seconds), 3600)
            minutes, rest = divmod(remainder, 60)
            return f"{hours}h{minutes:02d}m{rest:02d}s" if hours else f"{minutes}m{rest:02d}s"

        return f"{stamp(self.start)}-{stamp(self.end) if self.end is not None else 'end'}"

    @property
    def text(self) -> str:
        end = format_duration(self.end) if self.end is not None else "end"
        return f"{format_duration(self.start)} to {end}"


@dataclass(frozen=True)
class SubtitleTrackInfo:
    language_code: str
    language_name: str
    automatic: bool = False

    @property
    def display_name(self) -> str:
        if self.language_name and self.language_name != self.language_code:
            return f"{self.language_name} ({self.language_code})"
        return self.language_code


@dataclass(frozen=True)
class AudioTrackInfo:
    """One audio-only stream, for videos that carry several languages."""

    format_id: str
    language_code: str = ""
    language_name: str = ""
    note: str = ""
    abr: float | None = None
    ext: str = ""
    acodec: str = ""
    filesize: int | None = None

    def estimated_size_bytes(self, duration: float | None = None) -> int | None:
        return self.filesize or estimate_audio_size_bytes(duration, self.abr)

    @property
    def display_name(self) -> str:
        name = self.language_name or self.language_code or "Default audio"
        details = []
        if self.note and self.note.lower() not in {name.lower(), self.language_code.lower()}:
            details.append(self.note)
        if self.abr:
            details.append(f"{round(self.abr)} kbps")
        return f"{name} ({', '.join(details)})" if details else name


def _resolution_label(height: int, fps: float | None) -> str:
    if not fps or fps <= 0:
        return f"{height}p"
    rounded = round(fps)
    rate = str(rounded) if abs(fps - rounded) < 0.05 else f"{fps:.1f}"
    return f"{height}p {rate}fps"


@dataclass(frozen=True)
class Photo:
    """One picture, at the largest size the site gives out."""

    url: str
    width: int | None = None
    height: int | None = None
    # Bytes, once the server has been asked.
    size: int | None = None
    # Its real type, such as ".jpg", whatever the address says.  Empty until the
    # server has been asked.
    extension: str = ""
    # Other addresses of the same picture, best first.
    others: tuple[str, ...] = ()
    # A small version, for showing it.
    preview: str = ""
    name: str = ""

    @property
    def dimensions(self) -> str:
        return f"{self.width} \u00d7 {self.height}" if self.width and self.height else ""


@dataclass(frozen=True)
class VideoQuality:
    """One resolution and frame rate a video can be saved at."""

    format_id: str
    height: int
    fps: float | None
    has_audio: bool
    width: int | None = None
    extension: str | None = None
    estimated_size_bytes: int | None = None
    # False when the size was worked out from the speed of the stream.
    exact_size: bool = True
    # A smaller H.264 stream at the same resolution, when there is one.
    smaller_format_id: str | None = None
    smaller_size_bytes: int | None = None
    # The leanest stream that looks the same.  Clips are encoded again anyway,
    # so for them only the time it takes to arrive counts.
    lean_format_id: str = ""
    # The sound that is added when the picture comes without any.
    sound_id: str = ""
    # Shown instead of a resolution when the site does not state one.
    name: str = ""
    # HEVC, which Windows' own player cannot open without an add-on.
    needs_addon: bool = False
    portrait: bool = False

    @property
    def has_smaller_alternative(self) -> bool:
        return bool(
            self.smaller_format_id
            and self.smaller_format_id != self.format_id
            and self.smaller_size_bytes
            and self.estimated_size_bytes
            and 0 < self.smaller_size_bytes < self.estimated_size_bytes
        )

    @property
    def resolution_label(self) -> str:
        return self.name or _resolution_label(self.height, self.fps)

    @property
    def sort_key(self) -> tuple[int, float]:
        return self.height, self.fps or 0.0

    def for_preference(self, preference: StreamPreference) -> str:
        if preference is StreamPreference.SMALLER_FILE and self.has_smaller_alternative:
            return str(self.smaller_format_id)
        return self.format_id

    def size_for_preference(self, preference: StreamPreference) -> int | None:
        if preference is StreamPreference.SMALLER_FILE and self.has_smaller_alternative:
            return self.smaller_size_bytes
        return self.estimated_size_bytes


@dataclass(frozen=True)
class PlaylistQuality:
    """A resolution to aim for when the videos have not been read yet."""

    height: int
    fps: float | None = None

    @property
    def resolution_label(self) -> str:
        return _resolution_label(self.height, self.fps)


@dataclass(frozen=True)
class VideoInfo:
    video_id: str
    title: str
    duration: float | None = None
    thumbnail_url: str | None = None
    qualities: tuple[VideoQuality, ...] = ()
    audio_available: bool = False
    is_live: bool = False
    normalized_url: str = ""
    # False for a playlist entry that is private, deleted or otherwise closed.
    selectable: bool = True
    unavailable_reason: str = ""
    subtitle_tracks: tuple[SubtitleTrackInfo, ...] = ()
    audio_tracks: tuple[AudioTrackInfo, ...] = ()
    photos: tuple[Photo, ...] = ()
    # True when they only stand on the same page as something to play.
    photos_aside: bool = False
    site: str = ""
    uploader: str = ""
    # The playlist this video was opened from, if the link named one.
    playlist_url: str = ""
    # Its place in a post that holds several videos but has only one address.
    entry_index: int = 0
    # Something the user should know about what was found.
    note: str = ""
    # What the site needed before it answered, such as "impersonate" or
    # "sign_in".  "quick" is a first look that leaves the sizes out.
    via: tuple[str, ...] = ()

    @property
    def rough(self) -> bool:
        return "quick" in self.via

    @property
    def only_photos(self) -> bool:
        """Whether the photos are what this is about.  A slideshow may have music."""

        return bool(self.photos) and not self.qualities and not (self.photos_aside and self.audio_available)

    @property
    def manual_subtitle_tracks(self) -> tuple[SubtitleTrackInfo, ...]:
        return tuple(track for track in self.subtitle_tracks if not track.automatic)

    @property
    def automatic_subtitle_tracks(self) -> tuple[SubtitleTrackInfo, ...]:
        return tuple(track for track in self.subtitle_tracks if track.automatic)

    @property
    def natural_mode(self) -> DownloadMode:
        """The mode that suits what the link turned out to contain."""

        if self.qualities:
            return DownloadMode.VIDEO
        if self.only_photos:
            return DownloadMode.PHOTOS
        if self.audio_available:
            return DownloadMode.AUDIO
        if self.thumbnail_url:
            return DownloadMode.THUMBNAIL
        return DownloadMode.VIDEO


@dataclass(frozen=True)
class PlaylistInfo:
    playlist_id: str
    title: str
    videos: tuple[VideoInfo, ...]
    normalized_url: str = ""
    site: str = ""
    thumbnail_url: str | None = None
    # True when the list was longer than ClipDock reads in one go.
    truncated: bool = False
    # The pictures of a post that holds several videos as well.
    photos: tuple[Photo, ...] = ()

    @property
    def selectable_videos(self) -> tuple[VideoInfo, ...]:
        return tuple(video for video in self.videos if video.selectable)

    @property
    def album(self) -> VideoInfo:
        """Its pictures, as a post of their own."""

        return VideoInfo(self.playlist_id, self.title, normalized_url=self.normalized_url, site=self.site, thumbnail_url=self.thumbnail_url, photos=self.photos)


@dataclass(frozen=True)
class DownloadRequest:
    """One item whose details have been read."""

    url: str
    output_dir: Path
    mode: DownloadMode
    info: VideoInfo
    quality: VideoQuality | None = None
    audio_bitrate: int | None = None
    audio_track_id: str = ""
    merge_audio_track: bool = True
    keep_original_audio: bool = True
    preference: StreamPreference = StreamPreference.QUALITY
    subtitle_format: SubtitleFormat = SubtitleFormat.SRT
    subtitle_source: SubtitleSource = SubtitleSource.MANUAL
    subtitle_language: str = ""
    embed_cover: bool = True
    trim: Trim | None = None
    # Which pictures of a post to save, counted from 0.  None means all.
    photo_numbers: tuple[int, ...] | None = None
    photo_format: PhotoFormat = PhotoFormat.ORIGINAL
    # Pictures are made smaller than this many pixels a side.  0 leaves them.
    photo_side: int = 0
    # Whether several pictures get a folder of their own.
    photo_folder: bool = True
    # Pictures an earlier try already saved, by number.
    saved_photos: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class PlaylistDownloadRequest:
    """Several videos from one page, saved one after another."""

    url: str
    output_dir: Path
    info: PlaylistInfo
    quality: PlaylistQuality | None = None
    media: PlaylistMedia = PlaylistMedia.VIDEO
    audio_bitrate: int | None = None
    # None means every video that can be downloaded.
    selected_video_ids: tuple[str, ...] | None = None
    # Videos an earlier run already saved.  They are skipped, not saved twice.
    completed_video_ids: tuple[str, ...] = ()
    preference: StreamPreference = StreamPreference.QUALITY
    subtitle_format: SubtitleFormat = SubtitleFormat.SRT
    subtitle_source: SubtitleSource = SubtitleSource.MANUAL
    subtitle_language: str = ""
    embed_cover: bool = True
    # Folders with what an earlier try left behind.
    pieces: tuple[str, ...] = ()


@dataclass(frozen=True)
class LinkDownloadRequest:
    """A link that is read when its turn comes.

    Batches use this so that adding fifty links does not mean waiting for
    fifty pages, and so does a download continued after a restart.
    """

    url: str
    output_dir: Path
    media: DownloadMode = DownloadMode.VIDEO
    quality: PlaylistQuality | None = None
    audio_bitrate: int | None = None
    audio_track_id: str = ""
    merge_audio_track: bool = True
    keep_original_audio: bool = True
    preference: StreamPreference = StreamPreference.QUALITY
    subtitle_format: SubtitleFormat = SubtitleFormat.SRT
    subtitle_source: SubtitleSource = SubtitleSource.MANUAL
    subtitle_language: str = ""
    embed_cover: bool = True
    trim: Trim | None = None
    pieces: tuple[str, ...] = ()
    photo_numbers: tuple[int, ...] | None = None
    photo_format: PhotoFormat = PhotoFormat.ORIGINAL
    photo_side: int = 0
    photo_folder: bool = True
    saved_photos: tuple[tuple[int, str], ...] = ()


AnyRequest = DownloadRequest | PlaylistDownloadRequest | LinkDownloadRequest


@dataclass(frozen=True)
class ItemUpdate:
    """What just happened to one video of a playlist."""

    video_id: str
    title: str
    state: str  # "running", "saved" or "failed"
    path: Path | None = None
    reason: str = ""


@dataclass(frozen=True)
class ProgressEvent:
    phase: str
    percent: float | None
    message: str
    speed: str | None = None
    eta: str | None = None
    # Set once, when a link has been read and its title is known.
    info: VideoInfo | PlaylistInfo | None = None
    item: ItemUpdate | None = None
    # Where the unfinished pieces are, so exactly those can be deleted later.
    work: str = ""
    # Bytes that have arrived, and how many there will be.  0 is "not known".
    done: int = 0
    size: int = 0
    # False while the size is an estimate.
    exact: bool = True


@dataclass(frozen=True)
class DownloadResult:
    path: Path
    mode: DownloadMode
    paths: tuple[Path, ...] = ()
    # Set when a job stopped early but still saved usable files.
    warning: str = ""

    @property
    def all_paths(self) -> tuple[Path, ...]:
        return self.paths or (self.path,)


@dataclass(frozen=True)
class PlaylistDownloadResult:
    paths: tuple[Path, ...]
    total: int
    failures: tuple[ItemUpdate, ...] = ()
    lower_quality_count: int = 0
    media: PlaylistMedia = PlaylistMedia.VIDEO

    @property
    def success_count(self) -> int:
        return self.total - len(self.failures)


ProgressCallback = Callable[[ProgressEvent], None]
CancelCheck = Callable[[], bool]


@dataclass(frozen=True)
class SiteAccess:
    """How to sign in to sites that ask for it.  Nothing is sent until one does."""

    browser: str = ""
    cookie_file: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.browser or self.cookie_file)

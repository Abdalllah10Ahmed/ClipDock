from __future__ import annotations

import unittest

from youtube_downloader.core import formats
from youtube_downloader.core.models import PlaylistQuality, StreamPreference, VideoCodecFamily, codec_family_of, format_duration, format_size, parse_timestamp


def video(format_id: str, height: int | None = 1080, vcodec: str = "avc1", acodec: str = "none", **extra) -> dict:
    return {"format_id": format_id, "ext": "mp4", "height": height, "width": None if height is None else height * 16 // 9, "vcodec": vcodec, "acodec": acodec, **extra}


SOUND = {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 128, "filesize": 1_000_000}


class QualityTests(unittest.TestCase):
    def test_each_resolution_appears_once_best_first(self) -> None:
        found = formats.build_qualities([video("a", 720), video("b", 1080), video("c", 1080, tbr=9000), video("d", 1080, fps=60), SOUND])
        self.assertEqual([(item.resolution_label, item.format_id) for item in found], [("1080p 60fps", "d"), ("1080p", "c"), ("720p", "a")])

    def test_the_size_includes_the_sound_that_will_be_added(self) -> None:
        self.assertEqual(formats.build_qualities([video("a", filesize=5_000_000), SOUND])[0].estimated_size_bytes, 6_000_000)

    def test_a_clean_copy_beats_a_watermarked_one_at_any_bitrate(self) -> None:
        found = formats.build_qualities([video("clean", acodec="aac", tbr=1000), video("wm", acodec="aac", tbr=5000, format_note="watermarked")])
        self.assertEqual(found[0].format_id, "clean")

    def test_formats_that_play_everywhere_come_first(self) -> None:
        found = formats.build_qualities([video("hevc", vcodec="hvc1", tbr=9000), video("av1", vcodec="av01.0", tbr=5000), video("h264", tbr=1000), SOUND])
        self.assertEqual(found[0].format_id, "h264")
        self.assertFalse(found[0].needs_addon)

    def test_a_phone_video_is_named_by_its_short_side(self) -> None:
        found = formats.build_qualities([{**video("a", 1920, acodec="aac"), "width": 1080}])
        self.assertEqual(found[0].resolution_label, "1080p")
        self.assertIn("[width<=1080]", formats.video_selector(found[0], StreamPreference.QUALITY))

    def test_storyboards_and_sound_are_not_videos(self) -> None:
        board = {"format_id": "sb0", "ext": "mhtml", "vcodec": "none", "acodec": "none", "height": 180}
        self.assertEqual(formats.build_qualities([board, SOUND]), [])

    def test_sound_without_a_stated_codec_is_still_sound(self) -> None:
        sound = {"format_id": "hls-audio", "ext": "mp4", "vcodec": "none", "acodec": None}
        self.assertTrue(formats.carries_audio(sound))
        self.assertFalse(formats.carries_video(sound))
        self.assertEqual(formats.build_qualities([sound, video("v", 720)])[0].format_id, "v")

    def test_a_size_can_come_from_the_name_of_the_file(self) -> None:
        self.assertEqual(formats.build_qualities([{"format_id": "0", "ext": "mp4", "url": "https://x.test/a/clip_1080p.mp4?t=720p"}])[0].resolution_label, "1080p")

    def test_a_clip_is_made_from_the_leanest_stream(self) -> None:
        both = [video("big", 720, filesize=9_000_000), video("av1", 720, vcodec="av01.0", filesize=3_000_000), SOUND]
        quality = formats.build_qualities(both)[0]
        self.assertTrue(formats.video_selector(quality, StreamPreference.QUALITY, lean=True).startswith("av1+140/"))
        self.assertTrue(formats.video_selector(quality, StreamPreference.QUALITY).startswith("big+140/"))

    def test_an_hdr_stream_does_not_replace_an_ordinary_one(self) -> None:
        found = formats.build_qualities([video("sdr", 2160, vcodec="vp9", tbr=9000), video("hdr", 2160, vcodec="vp9", tbr=20000, dynamic_range="HDR10"), SOUND])
        self.assertEqual(found[0].format_id, "sdr")

    def test_the_sound_is_stereo_in_the_original_language(self) -> None:
        sounds = [
            {**SOUND, "language_preference": 10}, {**SOUND, "format_id": "258", "abr": 384, "audio_channels": 6, "language_preference": 10},
            {**SOUND, "format_id": "251", "ext": "webm", "acodec": "opus", "abr": 160, "language_preference": 10}, {**SOUND, "format_id": "140-es", "abr": 130, "language_preference": -1},
        ]
        self.assertEqual(formats.best_sound(sounds)["format_id"], "140")
        self.assertEqual(formats.build_qualities([video("v", filesize=1_000_000), *sounds])[0].estimated_size_bytes, 2_000_000)

    def test_named_qualities_are_used_when_nothing_else_is_known(self) -> None:
        found = formats.build_qualities([{"format_id": "sd", "ext": "mp4", "url": "x"}, {"format_id": "hd", "ext": "mp4", "url": "y"}])
        self.assertEqual([item.resolution_label for item in found], ["HD", "Standard quality"])

    def test_smaller_file_is_offered_only_when_one_exists(self) -> None:
        both = formats.build_qualities([video("big", filesize=9_000_000, tbr=900), video("small", filesize=3_000_000, tbr=300), SOUND])[0]
        self.assertEqual(both.for_preference(StreamPreference.SMALLER_FILE), "small")
        self.assertFalse(formats.build_qualities([video("big", filesize=9_000_000), SOUND])[0].has_smaller_alternative)

    def test_the_nearest_quality_is_never_above_the_target(self) -> None:
        available = tuple(formats.build_qualities([video("a", 2160), video("b", 720), video("c", 360), SOUND]))
        self.assertEqual(formats.nearest_quality(available, PlaylistQuality(1080)).height, 720)
        self.assertEqual(formats.nearest_quality(available, PlaylistQuality(240)).height, 360)

    def test_tracks_are_listed_once_per_language(self) -> None:
        tracks = formats.audio_tracks([{**SOUND, "language": "en"}, {**SOUND, "format_id": "139", "language": "en", "abr": 48}, {**SOUND, "format_id": "141", "language": "ar"}])
        self.assertEqual([(track.language_code, track.format_id) for track in tracks], [("ar", "141"), ("en", "140")])

    def test_a_live_chat_is_not_a_subtitle(self) -> None:
        self.assertEqual(formats.subtitle_tracks({"subtitles": {"live_chat": [{}], "en": [{"name": "English"}]}})[0].language_code, "en")


class ValueTests(unittest.TestCase):
    def test_codec_families_are_different_from_each_other(self) -> None:
        self.assertNotEqual(VideoCodecFamily.H264, VideoCodecFamily.VP9)
        self.assertIs(codec_family_of("av01.0.08M"), VideoCodecFamily.AV1)

    def test_times_are_read_the_way_people_write_them(self) -> None:
        for text, seconds in (("1:20", 80), ("01:02:45", 3765), ("80", 80), ("0:05.5", 5.5), (" 2:00 ", 120)):
            self.assertEqual(parse_timestamp(text), seconds, text)
        for text in ("", "abc", "1:75", "-3", "1:2:3:4"):
            self.assertIsNone(parse_timestamp(text), text)

    def test_sizes_and_durations_are_short(self) -> None:
        self.assertEqual(format_size(12_900_000), "12.3 MB")
        self.assertEqual(format_size(None), "size unavailable")
        self.assertEqual(format_duration(3765), "1:02:45")


if __name__ == "__main__":
    unittest.main()

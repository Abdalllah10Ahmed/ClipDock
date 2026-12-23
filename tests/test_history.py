from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from youtube_downloader.core import history
from youtube_downloader.core.history import History, Record, record_for, request_from
from youtube_downloader.core.models import (
    DownloadMode, DownloadRequest, LinkDownloadRequest, PlaylistDownloadRequest, PlaylistInfo, PlaylistMedia, PlaylistQuality, StreamPreference,
    SubtitleFormat, Trim, VideoInfo, VideoQuality,
)

OLD_FILE = [
    {
        "started": "2026-11-01T10:00:00", "finished": "2026-11-01T10:05:00", "mode": "video", "requested": "https://youtu.be/abc", "folder": "C:/Videos", "outcome": "paused",
        "reason": "kept", "succeeded": 0, "failed": 0, "total": 1, "items": [{"title": "A film", "destination": "C:/Videos", "outcome": "stopped", "reason": "", "url": "https://youtu.be/abc"}],
        "request": {"url": "https://youtu.be/abc", "mode": "video", "output_dir": "C:/Videos", "quality": {"format_id": "137", "height": 1080, "fps": 30}, "preference": "smaller_file"},
    },
    {
        "started": "2026-11-02T10:00:00", "finished": "2026-11-02T10:05:00", "mode": "queue", "requested": "2 links", "folder": "C:/Music", "outcome": "partial", "total": 2,
        "items": [
            {"title": "Song", "destination": "C:/Music/Song.mp3", "outcome": "saved", "reason": "", "url": "https://soundcloud.com/a/b"},
            {"title": "", "destination": "C:/Music", "outcome": "failed", "reason": "gone", "url": "https://soundcloud.com/a/c"},
        ],
        "request": {"urls": ["https://soundcloud.com/a/b", "https://soundcloud.com/a/c"], "media": "audio", "audio_bitrate": 192, "output_dir": "C:/Music"},
    },
]


class RecordTests(unittest.TestCase):
    def test_a_single_download_can_be_rebuilt_after_a_restart(self) -> None:
        info = VideoInfo("v", "A film", 90, "https://img/x.jpg", normalized_url="https://youtu.be/v", site="YouTube")
        request = DownloadRequest(
            "https://youtu.be/v", Path("C:/Videos"), DownloadMode.VIDEO, info, VideoQuality("137", 1080, 60.0, False), preference=StreamPreference.SMALLER_FILE,
            subtitle_format=SubtitleFormat.VTT, trim=Trim(80, 165),
        )
        record = Record(**json.loads(json.dumps(record_for(request).__dict__)))
        self.assertEqual((record.title, record.site, record.detail), ("A film", "YouTube", "1080p, 1:20 to 2:45"))
        rebuilt = request_from(record)
        self.assertIsInstance(rebuilt, LinkDownloadRequest)
        self.assertEqual((rebuilt.quality, rebuilt.trim), (PlaylistQuality(1080, 60.0), Trim(80, 165)))
        self.assertIs(rebuilt.preference, StreamPreference.SMALLER_FILE)

    def test_a_playlist_remembers_what_it_finished(self) -> None:
        videos = tuple(VideoInfo(name, name.title(), normalized_url=f"https://site.test/{name}") for name in ("one", "two", "three"))
        request = PlaylistDownloadRequest("https://site.test/list", Path("."), PlaylistInfo("p", "Mine", videos), PlaylistQuality(720), selected_video_ids=("one", "three"))
        record = record_for(request)
        with tempfile.TemporaryDirectory() as folder:
            saved = Path(folder) / "one.mp4"
            saved.write_bytes(b"x")
            record.note_item("one", "One", "saved", saved)
            record.note_item("three", "Three", "saved", Path(folder) / "deleted.mp4")
            rebuilt = request_from(record)
        self.assertEqual([video.video_id for video in rebuilt.info.videos], ["one", "three"])
        self.assertEqual(rebuilt.completed_video_ids, ("one",))
        self.assertIs(rebuilt.media, PlaylistMedia.VIDEO)

    def test_a_second_attempt_replaces_the_first_result(self) -> None:
        record = Record("P", "https://x", "playlist", ".")
        record.note_item("a", "A", "failed", reason="no")
        record.note_item("a", "A", "saved", Path("a.mp4"))
        self.assertEqual((len(record.items), record.failures), (1, []))


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "history.json"

    def test_records_survive_a_restart(self) -> None:
        store = History(self.path)
        store.records.append(Record("A", "https://x/1", "video", ".", state=history.COMPLETE))
        self.assertTrue(store.save())
        self.assertEqual([record.title for record in History(self.path).records], ["A"])
        self.assertEqual([path.name for path in self.path.parent.iterdir()], ["history.json"])

    def test_a_download_that_was_running_is_shown_as_interrupted(self) -> None:
        store = History(self.path)
        store.records.append(Record("A", "https://x/1", "video", ".", state=history.RUNNING))
        store.save()
        self.assertEqual(History(self.path).records[0].state, history.INTERRUPTED)

    def test_history_from_older_versions_is_kept(self) -> None:
        self.path.write_text(json.dumps(OLD_FILE), encoding="utf-8")
        film, song, missing = History(self.path).records
        self.assertEqual((film.title, film.state, film.detail), ("A film", "paused", "1080p"))
        self.assertEqual(request_from(film).quality, PlaylistQuality(1080, 30))
        self.assertEqual((song.state, song.mode, song.files), ("complete", "audio", [Path("C:/Music/Song.mp3")]))
        self.assertEqual((missing.state, missing.reason, request_from(missing).audio_bitrate), ("failed", "gone", 192))

    def test_the_old_list_is_kept_for_going_back(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path, copy = Path(folder) / "history.json", Path(folder) / "history.0.5.json"
            path.write_text(json.dumps(OLD_FILE), encoding="utf-8")
            History(path).save()
            self.assertEqual(json.loads(copy.read_text(encoding="utf-8")), OLD_FILE)
            self.assertNotEqual(json.loads(path.read_text(encoding="utf-8")), OLD_FILE)
            # The new list is not mistaken for an old one later on.
            copy.unlink()
            History(path).save()
            self.assertFalse(copy.exists())

    def test_a_damaged_file_is_set_aside_not_overwritten(self) -> None:
        self.path.write_text('[{"id": "1", "title"', encoding="utf-8")
        store = History(self.path)
        self.assertEqual(store.records, [])
        store.save()
        self.assertTrue(self.path.with_suffix(".damaged.json").exists())

    def test_one_bad_entry_does_not_lose_the_others(self) -> None:
        self.path.write_text(json.dumps([5, {"id": "x"}, {"id": "y", "title": "Good", "url": "u", "mode": "video", "folder": "."}]), encoding="utf-8")
        self.assertEqual([record.title for record in History(self.path).records], ["Good"])

    def test_only_the_oldest_finished_records_are_dropped(self) -> None:
        store = History(self.path)
        store.records = [Record(str(number), "u", "video", ".", state=history.RUNNING if number == 0 else history.COMPLETE) for number in range(history.MAX_RECORDS + 5)]
        store.save()
        self.assertEqual(len(store.records), history.MAX_RECORDS)
        self.assertEqual(store.records[0].title, "0", "a running download must never be dropped")


if __name__ == "__main__":
    unittest.main()

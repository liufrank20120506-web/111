"""预览音频格式与草稿回归测试。"""
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from types import SimpleNamespace

import chart_export
import library


class PreviewAudioTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "song.mp3"
        self.source.write_bytes(b"\0\0\0 ftypiso5")
        self.dest = self.source.with_suffix(".zip")
        self.data = library.new_project(music=str(self.source))

    def export(self, audio=None):
        chart_export.export_chart_zip(self.data, self.dest, preview=True,
                                      preview_audio=audio)

    def test_mp4_uses_decoded_frames(self):
        pcm = bytearray(b"\1\0\2\0" * 48)
        self.export(SimpleNamespace(decoder=None, pcm=pcm))
        with zipfile.ZipFile(self.dest) as package:
            with wave.open(package.open("audio.wav")) as track:
                self.assertEqual(track.getframerate(), 48000)
                self.assertEqual(track.getnchannels(), 2)
                self.assertEqual(track.readframes(48), pcm)
        self.assertEqual(self.source.read_bytes(), b"\0\0\0 ftypiso5")

    def test_pending_or_empty_audio(self):
        for decoder in (object(), None):
            with self.assertRaises(chart_export.ExportError):
                self.export(SimpleNamespace(decoder=decoder, pcm=b""))
        self.assertFalse(self.dest.exists())

    def test_vorbis_preserved(self):
        self.source.write_bytes(b"OggS" + bytes(24) + b"\1vorbis")
        self.export()
        with zipfile.ZipFile(self.dest) as package:
            self.assertEqual(package.read("audio.ogg"), self.source.read_bytes())

    def test_silent_draft(self):
        self.data["music"] = None
        self.export()
        with zipfile.ZipFile(self.dest) as package:
            self.assertEqual(package.namelist(), ["chart.json"])

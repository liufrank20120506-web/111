"""运行 python -m unittest test_editor_audio。模拟音频设备，不出声。"""

import unittest
from array import array
from pathlib import Path
from unittest.mock import patch

import editor_audio as audio


class Output:
    def __init__(self, *_):
        self.data = bytearray()
        self.processed = 0

    def setBufferSize(self, size):
        self.capacity = size

    def start(self):
        return self

    def bytesFree(self):
        return self.capacity - len(self.data) + self.processed * audio.FRAME_BYTES

    def write(self, data):
        self.data.extend(data)
        return len(data)

    def processedUSecs(self):
        return self.processed * 1_000_000 // audio.RATE

    def reset(self):
        self.data.clear()

    def deleteLater(self):
        pass


@patch.object(audio, "QAudioSink", Output)
class AudioTests(unittest.TestCase):
    def setUp(self):
        self.player = audio.EditorAudio(None, Path(__file__).with_name("hit.wav"))
        self.assertTrue(self.player.hit)

    def test_same_frame_after_reopen_or_seek(self):
        # 左声道放一个脉冲，音符对应的打击音放右声道。两者必须逐帧对齐。
        frame = 6123
        music = array("h", [0] * audio.RATE * 2)
        music[frame * 2] = 123
        note = {"start": frame / audio.RATE}
        for origin in (0, 0.083, 0.12, 0):
            player = audio.EditorAudio(None, Path(__file__).with_name("hit.wav"))
            player.hit = array("h", [0, 123])
            player.pcm.extend(music.tobytes())
            player.set_notes([note], [note])  # 同时的天键和地键只响一次。
            player.start(origin, 1)
            for step in (1440, 3600, 480):
                player.sink.processed += step
                player.pump()
            samples = array("h", player.sink.data)
            self.assertEqual(samples[::2], samples[1::2])
            self.assertEqual(samples[1::2].index(123), frame - round(origin * audio.RATE))
            self.assertEqual(sum(samples), 246)

    def test_wait_and_pause_do_not_advance_clock(self):
        player = self.player
        player.decoder = object()
        player.start(17.123, 1)
        self.assertIsNone(player.sink)
        self.assertEqual(player.position(), 17.123)
        player.decoder = None  # 音乐结束后的谱面也能继续试听。
        player.pump()
        self.assertEqual(player.position(), 17.123)
        player.sink.processed = 960
        self.assertAlmostEqual(player.position(), 17.143)
        old = player.sink
        player.stop()
        self.assertFalse(old.data)
        player.start(1.25, 1)
        self.assertEqual(player.position(), 1.25)

    def test_speed_and_full_hit_tail(self):
        player = self.player
        player.set_notes([], [{"start": 1.013}])
        for speed in (1, 0.75, 0.5):
            player.start(1, speed)
            player.sink.processed = 4320
            player.pump()
            self.assertAlmostEqual(player.position(), 1 + 0.09 * speed)
            samples = array("h", player.sink.data)
            index = 2 * round(0.013 * audio.RATE / speed)
            self.assertFalse(any(samples[:index]))
            self.assertEqual(samples[index:index + len(player.hit)], player.hit)

    def test_mute_and_clipping(self):
        player = self.player
        player.hit = array("h", [5000, -5000])
        player.set_notes([{"start": 0}], [])
        player.pcm.extend(array("h", [30000, -30000]).tobytes())
        for music, hits, expected in [(100, 100, 32767), (0, 50, 2500), (50, 0, 15000)]:
            player.music_volume, player.hit_volume = music, hits
            player.start(0, 1)
            self.assertEqual(array("h", player.sink.data)[0], expected)

    def test_song_preview_bounds_and_return_to_editing(self):
        player = self.player
        player.pcm.extend(array("h", [1000] * 2 * audio.RATE).tobytes())
        player.hit = array("h", [2000, 2000])
        player.set_notes([{"start": 0.5}], [])
        player.start(0.5, 1.0, clip_end=0.55)
        samples = array("h", player.sink.data)[::2]
        self.assertEqual(samples[0], 0)
        self.assertEqual(samples[1200], 1000)
        self.assertLess(samples[2399], 1000)
        self.assertFalse(any(samples[2400:]))
        player.start(0.5, 1.0)
        self.assertEqual(array("h", player.sink.data)[0], 3000)

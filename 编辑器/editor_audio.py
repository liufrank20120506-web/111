"""编辑器试听。歌曲、打击音和播放线共用同一个音频帧计数。"""

import math
import wave
from array import array
from bisect import bisect_left

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat, QAudioSink


RATE = 48000
FRAME_BYTES = 4  # 双声道，每声道 16 位
BLOCK = RATE // 50  # 每次合成 20 ms
OVERLAP = RATE // 100
SEARCH = RATE // 200


def load_hit(path):
    """将随程序提供的打击音一次性转换到输出采样率。"""
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() not in (1, 2):
            raise ValueError("打击音需要 16 位单声道或双声道 WAV")
        samples = array("h", wav.readframes(wav.getnframes()))
        channels = wav.getnchannels()
        result = array("h")
        for i in range(round(wav.getnframes() * RATE / wav.getframerate())):
            start = (i * wav.getframerate() // RATE) * channels
            result.append(samples[start])
            result.append(samples[start + channels - 1])
        return result


def stretch_block(pcm, start, previous):
    """慢放时在相近的波形处交叠拼接，保持音高。每段从绝对帧定位，避免累积误差。"""
    left = max(0, start - SEARCH) if previous else start
    right = start + SEARCH + BLOCK + OVERLAP
    data = array("h", pcm[left * FRAME_BYTES:right * FRAME_BYTES])
    data.extend([0] * max(0, (right - left) * 2 - len(data)))
    offset = 0
    if previous:
        # 用降采样的左声道比较相关性，先粗找再精找。静音时保持原位置。
        target = previous[::16].tolist()
        source = data[::2].tolist()

        def score(pos):
            segment = source[pos:pos + OVERLAP:8]
            return math.sumprod(target, segment) / math.sqrt(1 + math.sumprod(segment, segment))

        center = start - left
        best = max(range(0, 2 * SEARCH + 1, 4), key=score)
        if score(best) > 0:
            best = max(range(max(0, best - 3), min(2 * SEARCH, best + 3) + 1), key=score)
        else:
            best = center
        offset = best * 2
        for i, sample in enumerate(previous):
            weight = i // 2
            data[offset + i] = (sample * (OVERLAP - weight)
                                + data[offset + i] * weight) // OVERLAP
    end = offset + BLOCK * 2
    return data[offset:end], data[end:end + OVERLAP * 2]


class EditorAudio(QObject):
    failed = Signal(str)

    def __init__(self, parent, hit_path):
        super().__init__(parent)
        self.format = QAudioFormat()
        self.format.setSampleRate(RATE)
        self.format.setChannelCount(2)
        self.format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        try:
            self.hit = load_hit(hit_path)
        except (OSError, EOFError, wave.Error, ValueError):
            self.hit = array("h")
        self.music_volume = self.hit_volume = 100
        self.path = None
        self.decoder = self.sink = self.device = None
        self.pcm = bytearray()
        self.hits = []
        self.start_frame = 0
        self.speed = 1.0
        self.clip_end = None

    def music_duration_ms(self):
        """已解码的音乐长度，避免把谱面末尾的空白时间选进试听。"""
        if self.decoder is not None:
            return None
        return len(self.pcm) * 1000 // (RATE * FRAME_BYTES)

    def set_source(self, path):
        if path == self.path:
            return
        self.stop()
        self._release_decoder()
        self.pcm.clear()
        self.path = path
        if not path:
            return
        # 只从文件开头解码一次。拖动或暂停后直接按帧索引，避免 MP3 从不同
        # 压缩帧开始解码。无需等完整首歌，缓存覆盖目标位置就可以开始试听。
        decoder = self.decoder = QAudioDecoder(self)
        decoder.setAudioFormat(self.format)
        decoder.setSource(QUrl.fromLocalFile(str(path)))
        decoder.bufferReady.connect(self._read_audio)
        decoder.finished.connect(self._finished)
        decoder.error.connect(self._decode_error)
        decoder.start()

    def _read_audio(self):
        if self.sender() != self.decoder:
            return
        buffer = self.decoder.read()
        if buffer.isValid():
            self.pcm.extend(buffer.data())
        # 编辑器允许的最长谱面为 600 秒。
        if len(self.pcm) >= 600 * RATE * FRAME_BYTES:
            self._release_decoder()

    def _decode_error(self, _error):
        if self.sender() == self.decoder:
            message = self.decoder.errorString()
            self._release_decoder()
            self.failed.emit(message)

    def _finished(self):
        if self.sender() == self.decoder:
            self._release_decoder()

    def _release_decoder(self):
        decoder, self.decoder = self.decoder, None
        if decoder is not None:
            decoder.stop()
            decoder.deleteLater()

    def set_notes(self, notes, sky_notes):
        # 音符位置已是歌曲时间，不能在这里再次加上节拍线偏移。
        self.hits = sorted({round(n["start"] * RATE)
                            for group in (notes, sky_notes) for n in group})

    def start(self, seconds, speed, *, clip_end=None):
        self.stop()
        self.start_frame = round(seconds * RATE)
        self.clip_end = None if clip_end is None else round(clip_end * RATE)
        self.speed = speed
        self.written = 0
        self.overlap = None
        self.pending = b""
        self.pump()

    def stop(self):
        if self.sink is not None:
            self.sink.reset()  # 丢掉尚未播放的旧位置音频，不能在 seek 后继续响。
            self.sink.deleteLater()
            self.sink = self.device = None

    def position(self):
        # processedUSecs 只计设备实际处理的音频，不计加载、解码等待和缓冲停顿。
        elapsed = self.sink.processedUSecs() if self.sink is not None else 0
        return self.start_frame / RATE + elapsed * self.speed / 1_000_000

    def pump(self):
        """定时器仅补充设备缓冲区，刷新快慢不参与计算音符的发声时刻。"""
        # 单次最多补满一个缓冲区，避免在机器负载很高时占住界面线程。
        for _ in range(5):
            start = self.start_frame + round(self.written * self.speed)
            if (not self.pending and self.decoder
                    and len(self.pcm) < (start + BLOCK + SEARCH + OVERLAP) * FRAME_BYTES):
                return
            if self.sink is None:
                self.sink = QAudioSink(self.format, self)
                self.sink.setBufferSize(5 * BLOCK * FRAME_BYTES)
                self.device = self.sink.start()
                if self.device is None:
                    self.stop()
                    self.failed.emit("无法打开音频输出设备，请检查系统输出设置。")
                    return
            free = self.sink.bytesFree()
            if free <= 0:
                return
            if not self.pending:
                self.pending = self._render(start)
                self.written += BLOCK
            count = self.device.write(self.pending[:free])
            if count < 0:
                self.failed.emit("音频输出中断，请检查系统输出设置。")
                return
            self.pending = self.pending[count:]
            if self.pending or count == 0:
                return

    def _render(self, start):
        """将与本块有交集的打击音按采样位置叠入歌曲，包括上一块的音效尾音。"""
        if self.speed == 1.0:
            data = self.pcm[start * FRAME_BYTES:(start + BLOCK) * FRAME_BYTES]
            data = data.ljust(BLOCK * FRAME_BYTES, b"\0")
            samples = array("h", data)
        else:
            samples, self.overlap = stretch_block(self.pcm, start, self.overlap)
        if self.music_volume != 100:
            samples = array("h", (x * self.music_volume // 100 for x in samples))
        if self.clip_end is not None:
            # 选曲试听不混打击音，按照游戏里的时间包络淡入淡出，越过终点的缓冲帧静音。
            duration = self.clip_end - self.start_frame
            fade_in = min(RATE * 0.5, duration * 0.25)
            fade_out = min(RATE * 0.8, duration * 0.25)
            for i in range(BLOCK):
                frame = start + i
                gain = max(0.0, min(1.0, (frame - self.start_frame) / fade_in,
                                    (self.clip_end - frame) / fade_out))
                samples[2 * i] = round(samples[2 * i] * gain)
                samples[2 * i + 1] = round(samples[2 * i + 1] * gain)
        elif self.hit_volume and self.hit:
            first = bisect_left(self.hits, max(self.start_frame, start - len(self.hit) // 2))
            end = bisect_left(self.hits, start + round(BLOCK * self.speed))
            for frame in self.hits[first:end]:
                offset = 2 * (round((frame - self.start_frame) / self.speed) - self.written)
                for i in range(max(0, offset), min(len(samples), offset + len(self.hit))):
                    mixed = samples[i] + self.hit[i - offset] * self.hit_volume // 100
                    samples[i] = max(-32768, min(32767, mixed))
        return samples.tobytes()

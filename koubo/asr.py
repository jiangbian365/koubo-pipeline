"""语音识别：sherpa-onnx + SenseVoice，带 token 级时间戳。"""
from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

from .audio import Segment

DEFAULT_MODEL_DIR = Path(__file__).resolve().parent.parent / "models" / "sensevoice"


class SenseVoice:
    """懒加载的 SenseVoice 识别器，线程内复用。"""

    _lock = threading.Lock()
    _instance = None

    def __init__(self, model_dir: str | Path = DEFAULT_MODEL_DIR,
                 num_threads: int = 4, language: str = "zh", use_itn: bool = True):
        import sherpa_onnx

        model_dir = Path(model_dir)
        model = model_dir / "model.int8.onnx"
        tokens = model_dir / "tokens.txt"
        if not model.exists() or not tokens.exists():
            raise FileNotFoundError(f"模型缺失：{model_dir}，请先运行 python -m koubo.setup")

        kwargs = dict(model=str(model), tokens=str(tokens), num_threads=num_threads,
                      use_itn=use_itn, debug=False)
        try:
            self.rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(language=language, **kwargs)
        except TypeError:
            self.rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(**kwargs)

    @classmethod
    def get(cls, **kwargs) -> "SenseVoice":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(**kwargs)
            return cls._instance

    def transcribe(self, samples: np.ndarray, sr: int, segments: list[Segment],
                   batch_size: int = 12, on_progress=None) -> None:
        """就地把文本与 token 时间写回 speech 段落。"""
        targets = [s for s in segments if s.kind == "speech" and not s.deleted]
        mono = samples.mean(axis=1) if samples.ndim > 1 else samples
        total = len(targets)

        for offset in range(0, total, batch_size):
            batch = targets[offset:offset + batch_size]
            streams = []
            spans = []
            for seg in batch:
                # 两侧各留 60ms 上下文，减少切在字头上导致的识别错误
                a = max(0, int((seg.start - 0.06) * sr))
                b = min(len(mono), int((seg.end + 0.06) * sr))
                chunk = mono[a:b].astype(np.float32)
                st = self.rec.create_stream()
                st.accept_waveform(sr, chunk)
                streams.append(st)
                spans.append((seg, a / sr))

            self.rec.decode_streams(streams)

            for st, (seg, base) in zip(streams, spans):
                r = st.result
                seg.text = (r.text or "").strip()
                toks = list(getattr(r, "tokens", []) or [])
                tss = list(getattr(r, "timestamps", []) or [])
                seg.tokens = [[t, round(base + float(ts), 3)] for t, ts in zip(toks, tss)]

            if on_progress:
                on_progress(min(offset + batch_size, total), total)

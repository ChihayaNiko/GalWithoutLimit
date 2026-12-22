"""Local inference adapters. Imported only when a new voice is requested."""

import io
import math
import os
import re
import unicodedata
from collections import OrderedDict
from difflib import SequenceMatcher

import numpy as np
import soundfile as sf
import torch
from scipy.signal import resample_poly

RATE = 16000


def decode(raw):
    with sf.SoundFile(io.BytesIO(raw)) as source:
        rate = source.samplerate
        if not 8000 <= rate <= 96000 or source.channels > 2:
            raise ValueError("语音采样率或声道不支持")
        x = source.read(30 * rate, dtype="float32", always_2d=True).mean(axis=1)
    if rate != RATE:
        factor = math.gcd(rate, RATE)
        x = resample_poly(x, RATE // factor, rate // factor)
    return np.ascontiguousarray(x)


def normalize(text):
    return "".join(
        c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum()
    )


class Models:
    def __init__(self, root):
        required = (
            "sense/model.int8.onnx",
            "sense/tokens.txt",
            "ecapa/embedding_model.ckpt",
            "qwen/model.safetensors",
            "qwen/speech_tokenizer/model.safetensors",
        )
        if any(not (root / filename).is_file() for filename in required):
            raise ValueError("本地配音模型不完整，请运行 python -m src.voice_setup")
        os.environ["HF_HUB_OFFLINE"] = "1"
        from silero_vad import load_silero_vad, get_speech_timestamps
        import sherpa_onnx
        from speechbrain.inference.speaker import EncoderClassifier
        from speechbrain.utils.fetching import LocalStrategy
        from qwen_tts import Qwen3TTSModel

        self.vad = load_silero_vad(onnx=True)
        self.timestamps = get_speech_timestamps
        self.asr = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(root / "sense/model.int8.onnx"),
            tokens=str(root / "sense/tokens.txt"),
            num_threads=2,
            language="auto",
            use_itn=False,
        )
        ecapa = str(root / "ecapa")
        self.speaker = EncoderClassifier.from_hparams(
            source=ecapa,
            savedir=str(root / "speaker-runtime"),
            overrides={"pretrained_path": ecapa},
            local_strategy=LocalStrategy.COPY,
        )
        device = "cuda:0" if torch.cuda.is_available() else "cpu"
        self.tts = Qwen3TTSModel.from_pretrained(
            str(root / "qwen"),
            device_map=device,
            local_files_only=True,
            dtype=torch.float16 if device != "cpu" else torch.float32,
            attn_implementation="eager",
        )
        self.prompts = OrderedDict()

    def recognize(self, samples):
        stream = self.asr.create_stream()
        stream.accept_waveform(RATE, samples)
        self.asr.decode_stream(stream)
        result = stream.result

        def clean(s):
            return s.replace("<|", "").replace("|>", "").strip()

        return (
            re.sub(r"<\|.*?\|>", "", result.text).strip(),
            clean(result.lang).lower(),
            clean(result.emotion).upper(),
            clean(result.event).lower(),
        )

    def vector(self, samples):
        embedding = self.speaker.encode_batch(torch.from_numpy(samples).unsqueeze(0))
        v = embedding.detach().cpu().numpy().reshape(-1)
        return v / max(float(np.linalg.norm(v)), 1e-8)

    @torch.inference_mode()
    def analyze(self, raw):
        try:
            samples = decode(raw)
        except (sf.LibsndfileError, ValueError):
            return None
        if not samples.size or not np.isfinite(samples).all():
            return None
        spans = self.timestamps(torch.from_numpy(samples), self.vad, sampling_rate=RATE)
        if not spans or sum(s["end"] - s["start"] for s in spans) < RATE * 2:
            return None
        start, end = spans[0]["start"], spans[-1]["end"]
        x = samples[start:end]
        if not 3 * RATE <= len(x) <= 15 * RATE or np.mean(np.abs(x) >= 0.999) > 0.01:
            return None
        text, lang, emotion, event = self.recognize(x)
        if (
            not normalize(text)
            or lang not in ("zh", "ja")
            or event not in ("", "speech")
        ):
            return None
        return dict(
            text=text,
            language=lang,
            emotion=emotion,
            vector=self.vector(x).tolist(),
            start=start,
            end=end,
        )

    @torch.inference_mode()
    def synthesize(self, raw, profile, text, lang, key):
        if key not in self.prompts:
            x = decode(raw)[profile["start"] : profile["end"]]
            self.prompts[key] = self.tts.create_voice_clone_prompt(
                ref_audio=(x, RATE), ref_text=profile["text"], x_vector_only_mode=False
            )
            if len(self.prompts) > 12:
                self.prompts.popitem(last=False)
        self.prompts.move_to_end(key)
        waves, rate = self.tts.generate_voice_clone(
            text=text,
            language={"zh": "Chinese", "ja": "Japanese"}[lang],
            voice_clone_prompt=self.prompts[key],
            max_new_tokens=360,
        )
        out = io.BytesIO()
        if not np.isfinite(waves[0]).all() or len(waves[0]) > rate * 30:
            raise ValueError("生成语音异常或过长")
        sf.write(out, waves[0], rate, format="WAV", subtype="PCM_16")
        return out.getvalue()

    @torch.inference_mode()
    def verify(self, raw, profile, text, lang):
        samples = decode(raw)
        if len(samples) < RATE // 4 or np.mean(np.abs(samples) >= 0.999) > 0.01:
            return None
        spoken, detected, _, _ = self.recognize(samples)
        if detected != lang or not normalize(spoken):
            return None
        match = SequenceMatcher(
            None, normalize(text), normalize(spoken), autojunk=False
        ).ratio()
        similarity = float(np.dot(self.vector(samples), profile["vector"]))
        if match >= 0.70 and similarity >= float(
            os.getenv("GWL_VOICE_SIMILARITY", "0.35")
        ):
            return dict(similarity=similarity, transcript_match=match)
        return None

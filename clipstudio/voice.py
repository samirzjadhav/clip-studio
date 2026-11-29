"""Pulls the streamer's voice out of the game sound before speech recognition (Studio caption quality).

Speech recognition writes down whatever it hears, so game characters, music and gunfire turned into captions the
streamer never said. Demucs splits the audio into voice and everything else; only the voice is recognised. It is
heavy work, so it runs only on a PC strong enough for it (transcribe.caption_setup) and only on clip windows.
"""
import os
import subprocess

import numpy as np

from .media import HIDE, input_args
from .paths import data_dir, tool

RATE = 44100            # what the separation model was trained on
OUT_RATE = 16000        # what speech recognition reads
MODEL = "htdemucs"
_model = None


def available():
    try:
        import demucs.apply  # noqa: F401
        import torch  # noqa: F401
        return True
    except Exception:
        return False


def model_dir():
    path = os.path.join(data_dir(), "models", "demucs")
    os.makedirs(path, exist_ok=True)
    return path


def load():
    """The separation model, once per process. The first use downloads it (about 80 MB)."""
    global _model
    if _model is None:
        import torch
        from demucs.pretrained import get_model
        torch.hub.set_dir(model_dir())
        torch.set_num_threads(max((os.cpu_count() or 4) - 2, 2))
        _model = get_model(MODEL)
        _model.eval()
    return _model


def read_stereo(source, start, length, track=0):
    """(2, n) float32 at 44.1 kHz."""
    cmd = [tool("ffmpeg"), "-v", "error", "-ss", "%.3f" % max(start, 0), "-t", "%.3f" % length,
           *input_args(source), "-map", "0:a:%d" % track, "-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"]
    out = subprocess.run(cmd, capture_output=True, creationflags=HIDE)
    if out.returncode:
        raise RuntimeError(out.stderr.decode("utf-8", "replace").strip()[-200:])
    data = np.frombuffer(out.stdout[:len(out.stdout) // 8 * 8], dtype="<f4")
    return data.reshape(-1, 2).T.copy()


def separate(stereo):
    """The voice from a (2, n) 44.1 kHz slice, as 16 kHz mono float32 for speech recognition."""
    import torch
    from demucs.apply import apply_model
    from julius import resample_frac
    if stereo.shape[1] < RATE // 4:
        return np.zeros(0, np.float32)
    model = load()
    wav = torch.from_numpy(stereo)
    ref = wav.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8          # the model expects normalised audio, as its own tool does
    with torch.no_grad():
        stems = apply_model(model, ((wav - mean) / std)[None], device="cpu", shifts=0, split=True, overlap=.1,
                            progress=False)[0]
    voice = stems[model.sources.index("vocals")] * std + mean
    mono = resample_frac(voice.mean(0), RATE, OUT_RATE)
    return mono.numpy().astype(np.float32)


def voice_window(source, start, length, track=0):
    """Like media.audio_window, with the game sound taken out."""
    return separate(read_stereo(source, start, length, track))

"""Pull the soundtrack out of video files (and audio formats libsndfile can't read, like M4A).

Uses PyAV, which bundles FFmpeg, so nothing else has to be installed. The audio is written
as FLAC: lossless, about half the size of WAV, and readable by the rest of the app.
"""
import os

import soundfile as sf

try:
    import av
except Exception:  # pragma: no cover
    av = None

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg", ".3gp", ".ts")
EXTRA_AUDIO_EXTS = (".m4a", ".aac", ".wma", ".ac3", ".amr")


class NoAudio(Exception):
    pass


def available():
    return av is not None


def needs_extract(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in VIDEO_EXTS or ext in EXTRA_AUDIO_EXTS:
        return True
    try:
        sf.info(path)
        return False
    except Exception:
        return True  # let FFmpeg have a go at anything libsndfile can't open


def extract_audio(src, dest, progress=None, cancelled=lambda: False):
    """Decode the first audio track of src into a FLAC file at dest. Returns its duration in seconds."""
    if av is None:
        raise RuntimeError("Video support isn't installed (pip install av).")
    with av.open(src) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise NoAudio("This file has no sound to extract.")
        cc = stream.codec_context
        rate = cc.sample_rate or 48000
        channels = 1 if (getattr(cc, "channels", None) or 2) == 1 else 2
        resampler = av.AudioResampler(format="s16", layout="mono" if channels == 1 else "stereo", rate=rate)
        total = float(container.duration) / av.time_base if container.duration else None
        frames = 0
        with sf.SoundFile(dest, "w", samplerate=rate, channels=channels, format="FLAC", subtype="PCM_16") as out:
            def write(chunks):
                nonlocal frames
                for f in chunks:
                    arr = f.to_ndarray().reshape(-1, channels)
                    out.write(arr)
                    frames += len(arr)

            for i, frame in enumerate(container.decode(stream)):
                if cancelled():
                    raise RuntimeError("cancelled")
                write(resampler.resample(frame))
                if progress and total and i % 50 == 0:
                    progress(min(1.0, frames / rate / total))
            write(resampler.resample(None))  # flush
    if frames == 0:
        os.remove(dest)
        raise NoAudio("This file's sound track is empty.")
    return frames / rate

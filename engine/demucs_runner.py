"""Run Demucs with a stable SoundFile audio backend on modern torchaudio."""

from __future__ import annotations

import sys

import soundfile as sf
import torch
import torchaudio


def soundfile_load(
    uri,
    frame_offset: int = 0,
    num_frames: int = -1,
    normalize: bool = True,
    channels_first: bool = True,
    **_kwargs,
):
    frames = num_frames if num_frames and num_frames > 0 else -1
    audio, sample_rate = sf.read(
        str(uri),
        start=max(0, frame_offset),
        frames=frames,
        dtype="float32",
        always_2d=True,
    )
    tensor = torch.from_numpy(audio.T.copy() if channels_first else audio.copy())
    return tensor, sample_rate


def soundfile_save(uri, src, sample_rate: int, channels_first: bool = True, **kwargs):
    tensor = src.detach().cpu()
    if channels_first:
        tensor = tensor.transpose(0, 1)
    bits = kwargs.get("bits_per_sample")
    subtype = {16: "PCM_16", 24: "PCM_24", 32: "FLOAT"}.get(bits, "PCM_16")
    sf.write(str(uri), tensor.numpy(), sample_rate, subtype=subtype)


torchaudio.load = soundfile_load
torchaudio.save = soundfile_save

from demucs.separate import main  # noqa: E402


if __name__ == "__main__":
    main(sys.argv[1:])

from array import array
import random
import subprocess
import sys
import wave


def _noise_seed(seed, call_id):
    value = f"{seed}:{call_id}:piper-background-noise"
    return int.from_bytes(value.encode("utf-8"), "little") % (2**64)


def add_background_noise(source_path, output_path, seed, call_id, interrupted=False):
    with wave.open(str(source_path), "rb") as source:
        params = source.getparams()
        if params.nchannels != 1 or params.sampwidth != 2 or params.comptype != "NONE":
            raise ValueError("Piper output must be uncompressed mono 16-bit PCM WAV.")
        frames = source.readframes(source.getnframes())

    samples = array("h")
    samples.frombytes(frames)
    if sys.byteorder != "little":
        samples.byteswap()

    rng = random.Random(_noise_seed(seed, call_id))
    amplitude = 1200 if interrupted else 500
    for index, sample in enumerate(samples):
        noise = int(rng.gauss(0, amplitude))
        samples[index] = max(-32768, min(32767, sample + noise))

    if interrupted and samples:
        gap_length = min(len(samples) // 12, 1800)
        gap_start = len(samples) // 2
        for index in range(gap_start, min(gap_start + gap_length, len(samples))):
            samples[index] = 0

    if sys.byteorder != "little":
        samples.byteswap()
    with wave.open(str(output_path), "wb") as target:
        target.setparams(params)
        target.writeframes(samples.tobytes())


def render_with_piper(
    executable,
    model_path,
    text,
    output_path,
    seed,
    call_id,
    interrupted=False,
):
    temporary_path = output_path.with_name(output_path.stem + ".piper.wav")
    try:
        try:
            subprocess.run(
                [
                    executable,
                    "--model",
                    str(model_path),
                    "--output_file",
                    str(temporary_path),
                ],
                input=text,
                text=True,
                check=True,
                capture_output=True,
            )
        except subprocess.CalledProcessError as error:
            details = error.stderr.strip() if error.stderr else "no error details"
            raise RuntimeError(f"Piper could not synthesize {call_id}: {details}") from error
        add_background_noise(
            temporary_path,
            output_path,
            seed=seed,
            call_id=call_id,
            interrupted=interrupted,
        )
    finally:
        temporary_path.unlink(missing_ok=True)

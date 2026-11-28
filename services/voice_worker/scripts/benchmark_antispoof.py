import argparse
from pathlib import Path
import time

import numpy as np
import soundfile as sf

from voice_worker.antispoof import AntiSpoofAnalyzer, MockAntiSpoofModel


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Measure anti-spoof inference real-time factor."
    )
    parser.add_argument("--audio", type=Path, help="Optional input WAV file.")
    parser.add_argument(
        "--duration-seconds",
        type=float,
        default=10.0,
        help="Generated benchmark duration when --audio is omitted.",
    )
    parser.add_argument("--model-path", help="Override the MODEL_PATH environment value.")
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Use deterministic mock logits instead of an ONNX model.",
    )
    arguments = parser.parse_args()

    if arguments.audio:
        audio, sample_rate = sf.read(
            arguments.audio,
            dtype="float32",
            always_2d=True,
        )
    else:
        if arguments.duration_seconds <= 0:
            parser.error("--duration-seconds must be positive.")
        sample_rate = 16000
        length = int(arguments.duration_seconds * sample_rate)
        seconds = np.arange(length, dtype=np.float32) / sample_rate
        audio = (0.1 * np.sin(2 * np.pi * 440 * seconds)).astype(np.float32)

    duration_seconds = len(audio) / sample_rate
    if duration_seconds <= 0:
        parser.error("Benchmark audio must contain at least one sample.")
    analyzer = AntiSpoofAnalyzer(
        model_path=arguments.model_path,
        model=MockAntiSpoofModel() if arguments.mock else None,
    )
    started = time.perf_counter()
    result = analyzer.analyze(audio, sample_rate)
    elapsed_seconds = time.perf_counter() - started

    if not result.available:
        print(f"Benchmark unavailable: {result.error}")
        return 1
    real_time_factor = elapsed_seconds / duration_seconds
    print(f"Audio duration: {duration_seconds:.3f}s")
    print(f"Processing time: {elapsed_seconds:.3f}s")
    print(f"Real-time factor (RTF): {real_time_factor:.4f}x")
    print(result.reason)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

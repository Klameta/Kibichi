import argparse
import asyncio
import base64
import binascii
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import time
import uuid

import numpy as np
import soundfile as sf
import websockets

from .protocol import encrypt_envelope

CHUNK_SECONDS = 2
DEFAULT_SAMPLE_RATE = 16000


def _key_from_arguments(value):
    encoded = value or os.environ.get("CALL_SIMULATOR_KEY")
    if not encoded:
        raise ValueError("Pass --key-base64 or set CALL_SIMULATOR_KEY.")
    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("Call-stream key must be valid base64.") from error
    if len(key) != 32:
        raise ValueError("Call-stream AES-256-GCM key must be 32 bytes.")
    return key


def _metadata(args):
    value = {
        "type": "metadata",
        "metadata": {
            "number_type": args.number_type,
            "cell_id": args.cell_id,
            "sector": args.sector,
        },
    }
    if args.aml_latitude is not None or args.aml_longitude is not None:
        if args.aml_latitude is None or args.aml_longitude is None:
            raise ValueError("AML requires both --aml-latitude and --aml-longitude.")
        value["metadata"]["aml_position"] = {
            "latitude": args.aml_latitude,
            "longitude": args.aml_longitude,
        }
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


def _audio_chunks(audio, sample_rate):
    values = np.asarray(audio, dtype=np.float32)
    samples_per_chunk = CHUNK_SECONDS * sample_rate
    for start in range(0, len(values), samples_per_chunk):
        chunk = values[start : start + samples_per_chunk]
        if len(chunk) < samples_per_chunk:
            padding = [(0, samples_per_chunk - len(chunk))]
            if chunk.ndim == 2:
                padding.append((0, 0))
            chunk = np.pad(chunk, padding)
        wav = BytesIO()
        sf.write(wav, chunk, sample_rate, format="WAV", subtype="PCM_16")
        yield wav.getvalue()


async def _print_responses(websocket, *, wait_seconds=0.1):
    received = []
    while True:
        try:
            response = await asyncio.wait_for(websocket.recv(), timeout=wait_seconds)
        except asyncio.TimeoutError:
            break
        received.append(response)
        print(response)
        if json.loads(response).get("type") == "error":
            raise RuntimeError(response)
    return received


async def replay(args):
    key = _key_from_arguments(args.key_base64)
    audio, sample_rate = sf.read(
        Path(args.wav),
        dtype="float32",
        always_2d=True,
    )
    chunks = list(_audio_chunks(audio, sample_rate))
    if not chunks:
        raise ValueError("Scenario WAV contains no audio.")
    call_id = str(uuid.UUID(args.call_id)) if args.call_id else str(uuid.uuid4())
    url = args.url.rstrip("/") + f"/v1/calls/{call_id}/stream"
    metadata_bytes = _metadata(args)
    sequence = 0
    metadata_sent = False
    started = time.monotonic()
    next_chunk_at = started
    print(f"Call {call_id}: replaying {len(chunks)} synthetic chunks to {url}")

    async with websockets.connect(url, max_size=1024 * 1024) as websocket:
        if args.late_metadata_seconds <= 0:
            await websocket.send(
                encrypt_envelope(
                    args.kid, key, call_id, sequence, metadata_bytes, args.format
                )
            )
            sequence += 1
            metadata_sent = True
            await _print_responses(websocket)

        for index, chunk in enumerate(chunks):
            delay = next_chunk_at - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            next_chunk_at += CHUNK_SECONDS

            if index in args.drop_chunk:
                print(f"Simulating dropped audio chunk {index}.")
                sequence += 1
            else:
                await websocket.send(
                    encrypt_envelope(args.kid, key, call_id, sequence, chunk, args.format)
                )
                sequence += 1
                await _print_responses(websocket)

            if (
                not metadata_sent
                and time.monotonic() - started >= args.late_metadata_seconds
            ):
                await websocket.send(
                    encrypt_envelope(
                        args.kid, key, call_id, sequence, metadata_bytes, args.format
                    )
                )
                sequence += 1
                metadata_sent = True
                await _print_responses(websocket)

        if not metadata_sent:
            delay = args.late_metadata_seconds - (time.monotonic() - started)
            if delay > 0:
                await asyncio.sleep(delay)
            await websocket.send(
                encrypt_envelope(
                    args.kid, key, call_id, sequence, metadata_bytes, args.format
                )
            )
            await _print_responses(websocket)

        await _print_responses(websocket)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m call_simulator",
        description="Replay synthetic WAV audio and fake telephony metadata over WebSocket.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    replay_parser = subparsers.add_parser("replay", help="replay a synthetic call WAV")
    replay_parser.add_argument("--wav", required=True, help="Synthetic scenario WAV path.")
    replay_parser.add_argument(
        "--url",
        default="ws://localhost:8080",
        help="WebSocket service origin; the API path is appended automatically.",
    )
    replay_parser.add_argument("--call-id", default=None, help="Call UUID (generated by default).")
    replay_parser.add_argument("--kid", required=True, help="Configured call-stream key id.")
    replay_parser.add_argument(
        "--key-base64",
        default=None,
        help="Base64 AES-256-GCM key; defaults to CALL_SIMULATOR_KEY.",
    )
    replay_parser.add_argument(
        "--format",
        choices=("json", "cbor"),
        default="json",
        help="Envelope wire encoding.",
    )
    replay_parser.add_argument(
        "--number-type",
        choices=("mobile", "fixed_line", "voip", "unknown"),
        default="mobile",
    )
    replay_parser.add_argument("--cell-id", default="synthetic-cell-001")
    replay_parser.add_argument("--sector", default="synthetic-sector-a")
    replay_parser.add_argument("--aml-latitude", type=float)
    replay_parser.add_argument("--aml-longitude", type=float)
    replay_parser.add_argument(
        "--drop-chunk",
        action="append",
        type=int,
        default=[],
        help="Zero-based chunk index to omit while retaining its sequence number.",
    )
    replay_parser.add_argument(
        "--late-metadata-seconds",
        type=float,
        default=0,
        help="Delay fake telephony metadata while audio continues to queue.",
    )
    replay_parser.set_defaults(handler=replay)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        asyncio.run(args.handler(args))
        return 0
    except (OSError, RuntimeError, ValueError, websockets.WebSocketException) as error:
        print(f"call_simulator: {error}", file=sys.stderr)
        return 2

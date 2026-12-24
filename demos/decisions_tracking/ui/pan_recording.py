import asyncio
import json
import logging
import queue
import threading
import time
import uuid
from contextlib import suppress
from fractions import Fraction

import av
from PIL import Image, ImageDraw, ImageFont, ImageOps

from demos.decisions_tracking.pan_tracking import _reference, _rgb


def decision_text(row):
    decision = row.get("decision", {})
    confidence = decision.get("confidence")
    confidence = "-" if confidence is None else f"{confidence:.3g}"
    before = row.get("input_feedback") or {}
    after = row.get("result_feedback") or {}
    delta = "-"
    if (
        before.get("valid")
        and after.get("valid")
        and before["source"] == after["source"]
    ):
        delta = f"{abs(after['position_rad'] - before['position_rad']):.4f}"
    limits = row["thresholds"]
    outcome = "thresholds_changed" if row.get("thresholds_changed") else row["outcome"]
    return (
        f"Last choice   {decision.get('choice', '-')}   /   {outcome}\n"
        f"Confidence   {confidence}   (min {limits['min_confidence']:.4g})"
        f"        Pan change   {delta} rad   (max {limits['max_displacement_rad']:.4g})"
    )


class PanRecording:
    def __init__(self, directory, overlay):
        self.path = directory / f"pan-{uuid.uuid4().hex}.mp4"
        self.overlay = overlay
        self.latest = None
        self.started_ns = time.monotonic_ns()
        self.dropped = 0
        self.previous_ns = None
        self.frames = queue.Queue(maxsize=6)
        self.closed = threading.Event()
        self.worker = asyncio.create_task(asyncio.to_thread(self._encode))

    def offer(self, packet):
        if self.worker.done() or self.closed.is_set():
            return
        stamp = packet.sample_metadata.host_receipt_steady_ns
        if stamp < self.started_ns:
            return
        if self.previous_ns is not None and stamp - self.previous_ns < 1000:
            self.dropped += 1
            return
        try:
            self.frames.put_nowait((packet, self.latest))
            self.previous_ns = stamp
        except queue.Full:
            self.dropped += 1

    async def finish(self):
        self.closed.set()
        return await self.worker

    def _encode(self):
        partial = self.path.with_suffix(".part")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with av.open(
                str(partial), "w", format="mp4"
            ) as output, self.path.with_suffix(".jsonl").open("x") as metadata:
                self._write(output, metadata)
            partial.replace(self.path)
            return self.path
        except Exception:
            logging.exception("Could not save pan recording")
            with suppress(OSError):
                partial.unlink(missing_ok=True)
                self.path.with_suffix(".jsonl").unlink(missing_ok=True)
            return None

    def _write(self, output, metadata):
        stream = None
        font = ImageFont.load_default(size=16) if self.overlay else None
        while not self.closed.is_set() or not self.frames.empty():
            try:
                packet, decision = self.frames.get(timeout=0.05)
            except queue.Empty:
                continue
            reference = _reference(packet)
            stamp = reference["receipt_ns"]
            rgb = _rgb(packet.image)
            image = Image.frombytes("RGB", (rgb.width, rgb.height), rgb.pixels)
            image = ImageOps.expand(
                image,
                (0, 0, rgb.width % 2, rgb.height % 2 + (60 if font else 0)),
                fill="#101519",
            )
            if font:
                label = (
                    decision_text(decision)
                    if decision
                    else "Waiting for first decision"
                )
                ImageDraw.Draw(image).multiline_text(
                    (12, rgb.height + 8), label, font=font, fill="#b6f6e6", spacing=6
                )
            if stream is None:
                first = stamp
                stream = output.add_stream(
                    "libx264",
                    options={"preset": "veryfast", "crf": "20", "tune": "zerolatency"},
                )
                stream.width, stream.height = image.size
                stream.pix_fmt = "yuv420p"
                stream.codec_context.thread_count = 2
                stream.codec_context.time_base = Fraction(1, 1000000)
            if image.size != (stream.width, stream.height):
                raise ValueError("Camera size changed during recording")
            frame = av.VideoFrame.from_image(image)
            frame.pts = (stamp - first) // 1000
            frame.time_base = stream.codec_context.time_base
            for encoded in stream.encode(frame):
                output.mux(encoded)
            reference.update(
                pts_us=(stamp - first) // 1000,
                clock_id=packet.sample_metadata.host_clock_id,
                discontinuity=packet.sample_metadata.discontinuity,
                decision_request=decision.get("request") if decision else None,
            )
            metadata.write(json.dumps(reference) + "\n")
        if stream is None:
            raise ValueError("No valid frames received during this run")
        for encoded in stream.encode():
            output.mux(encoded)

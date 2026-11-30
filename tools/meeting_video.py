"""指定された録画から、時刻付きの発言と画面の画像を取り出します。"""

import argparse
import json
import math
import tempfile
from pathlib import Path

import av
import numpy as np

SAMPLE_RATE = 16_000
CHUNK_SECONDS = 90
FORMATS = {".mp4": "mov", ".mov": "mov", ".m4v": "mov", ".mkv": "matroska", ".webm": "matroska"}


def open_recording(path):
    # 録画だけを開き、プレイリストや外部の参照先は読みません。
    return av.open(str(path), format=FORMATS[path.suffix.lower()],
                   options={"protocol_whitelist": "file", "enable_drefs": "0"})


def timeline(container):
    streams = [s for s in container.streams if s.type in ("audio", "video")]
    start = container.start_time
    origin = start / av.time_base if start is not None else min(
        (float(s.start_time * s.time_base) for s in streams if s.start_time is not None), default=0.0)
    ends = [float((s.start_time or 0) * s.time_base + s.duration * s.time_base) - origin
            for s in streams if s.duration is not None]
    if container.duration is not None:
        ends.append(container.duration / av.time_base)
    return origin, max(ends, default=0.0)


def overview_times(duration):
    last = max(0.0, duration - min(0.5, duration / 4))
    count = min(12, max(2, math.ceil(duration / 120) + 1))
    return sorted({round(last * i / (count - 1), 3) for i in range(count)})


def save_frames(path, folder, origin, targets):
    images = []
    with open_recording(path) as media:
        stream = media.streams.video[0]
        for target in targets:
            tick = int((origin + target) / float(stream.time_base))
            media.seek(tick, stream=stream, backward=True)
            candidate = None
            for frame in media.decode(stream):
                if frame.time is None:
                    continue
                candidate = frame
                if frame.time - origin >= target - 0.001:
                    break
            if candidate is None:
                continue
            actual = round(max(0.0, candidate.time - origin), 3)
            if images and images[-1]["seconds"] == actual:
                continue
            picture = candidate.to_image().convert("RGB")
            picture.thumbnail((1600, 1200))
            name = f"frame-{round(actual * 1000):010d}.jpg"
            picture.save(folder / name, quality=90)
            images.append({"seconds": actual, "file": name})
    return images


def write_pcm(path, stream_index, origin, duration, pcm):
    # 音ずれを防ぐため、無音の間も録画の時刻に合わせます。
    limit = math.ceil(duration * SAMPLE_RATE)
    with open_recording(path) as media:
        stream = media.streams[stream_index]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)

        def write_samples(samples):
            for sample in samples:
                block = sample.to_ndarray().reshape(-1).astype("<i2", copy=False)
                pos = pcm.tell() // 2
                if sample.pts is not None:
                    pos = round((float(sample.pts * sample.time_base) - origin) * SAMPLE_RATE)
                if pos < 0:
                    block = block[-pos:]
                    pos = 0
                if pos >= limit or not block.size:
                    continue
                pcm.seek(pos * 2)
                pcm.write(block[:limit - pos].tobytes())

        for frame in media.decode(stream):
            write_samples(resampler.resample(frame))
        write_samples(resampler.resample(None))
    return pcm.seek(0, 2) // 2


def transcribe(pcm, length, model, destination):
    # 90秒ずつ読み、境目の発言は前後2秒を含めて認識します。
    with destination.open("x", encoding="utf-8") as log:
        for begin in range(0, length, CHUNK_SECONDS * SAMPLE_RATE):
            stop = min(length, begin + CHUNK_SECONDS * SAMPLE_RATE)
            left = max(0, begin - 2 * SAMPLE_RATE)
            right = min(length, stop + 2 * SAMPLE_RATE)
            pcm.seek(left * 2)
            samples = np.frombuffer(pcm.read((right - left) * 2), dtype="<i2")
            audio = samples.astype(np.float32) / 32768.0
            lines, _ = model.transcribe(audio, language="ja", beam_size=3, vad_filter=True,
                                        condition_on_previous_text=False)
            kept = []
            for line in lines:
                start = max(0.0, left / SAMPLE_RATE + line.start)
                end = min(length / SAMPLE_RATE, left / SAMPLE_RATE + line.end)
                middle = (start + end) / 2
                if begin / SAMPLE_RATE <= middle < stop / SAMPLE_RATE and line.text.strip():
                    kept.append({"start": round(start, 2), "end": round(end, 2),
                                 "text": line.text.strip()})
            record = {"checked_from": begin / SAMPLE_RATE, "checked_to": stop / SAMPLE_RATE,
                      "segments": kept}
            log.write(json.dumps(record, ensure_ascii=False) + "\n")
            log.flush()


def run(args):
    path = args.recording.expanduser().resolve(strict=True)
    if not path.is_file() or path.suffix.lower() not in FORMATS:
        raise ValueError("MP4、MOV、M4V、MKV、WebM の録画を1件指定してください。")
    with open_recording(path) as media:
        origin, duration = timeline(media)
        has_video = bool(media.streams.video)
        audio_tracks = [s.index for s in media.streams.audio]
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("録画の長さを取得できませんでした。")
    if args.audio_track is not None and args.audio_track not in audio_tracks:
        raise ValueError(f"音声トラックは次から選んでください。{audio_tracks}")
    if any(not math.isfinite(t) or not 0 <= t < duration for t in args.at):
        raise ValueError(f"指定する秒は0以上、{duration:.3f}秒未満です。")
    directory = Path(tempfile.mkdtemp(prefix="meeting-review-", dir=args.output_parent))
    print(str(directory), flush=True)
    manifest = {"recording": path.name, "duration_seconds": round(duration, 3),
                "status": "incomplete", "frames": [], "audio_tracks": audio_tracks,
                "audio_status": "not_processed", "time_unit": "seconds"}
    manifest_path = directory / "meeting.json"

    def save_manifest():
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    save_manifest()
    try:
        targets = sorted(set(args.at)) if args.at else overview_times(duration)
        if has_video:
            manifest["frames"] = save_frames(path, directory, origin, targets)
        manifest["frame_targets"] = targets if has_video else []
        save_manifest()
        if args.frames_only:
            manifest["audio_status"] = "not_requested"
        elif not audio_tracks:
            manifest["audio_status"] = "no_audio_track"
        else:
            from faster_whisper import WhisperModel

            track = args.audio_track if args.audio_track is not None else audio_tracks[0]
            manifest["selected_audio_track"] = track
            manifest["transcript"] = "transcript.jsonl"
            save_manifest()
            with tempfile.TemporaryFile(dir=directory) as pcm:
                length = write_pcm(path, track, origin, duration, pcm)
                if length:
                    model = WhisperModel("small", device="cpu", compute_type="int8",
                                         cpu_threads=4, local_files_only=True)
                    transcribe(pcm, length, model, directory / manifest["transcript"])
                manifest["audio_end_seconds"] = round(length / SAMPLE_RATE, 3)
                manifest["audio_status"] = "transcribed" if length else "no_decoded_audio"
        manifest["status"] = "completed"
    finally:
        save_manifest()
    return directory


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--at", type=float, nargs="+", default=[])
    parser.add_argument("--audio-track", type=int)
    parser.add_argument("--frames-only", action="store_true")
    parser.add_argument("--output-parent", type=Path)
    run(parser.parse_args())

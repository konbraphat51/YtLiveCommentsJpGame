"""Phase 0 spike: compares cheap OpenAI vision models on stream frames.

Ground truth: GAME frames come from streams whose game card and title name the same game (sampled at 30-80% of the
stream); NON_GAME frames come from opening/ending/waiting chapters. Disagreements are adjudicated by looking at frames.
Arms "low@<width>" shrink each frame to that width (storyboard-sized, JPEG-compressed) and enlarge it back, to test storyboard thumbnails.
Usage: uv run python Scripts/VisionModelSpike.py sample|classify|score
Outputs go to <DATA_DIR>/Spike/Vision/ (git-ignored); the summary belongs in ResearchNotes.
"""

from __future__ import annotations

import base64
import io
import json
import os
import random
import subprocess
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from PIL import Image
from yt_dlp import YoutubeDL
from yt_dlp.utils import download_range_func

from GameChatCollector.Attribution.EvidenceExtractors import ChapterEvidenceExtractor, TitleEvidenceExtractor
from GameChatCollector.CliContext import Context
from GameChatCollector.Domain.Video import Video, VideoState
from GameChatCollector.Settings import Settings
from GameChatCollector.Stages.AttributionStage import AttributionStage
from GameChatCollector.Vision.CostTracker import to_spend_day
from GameChatCollector.VisionWiring import build_cost_tracker

OUT_DIR = Settings().data_dir / "Spike" / "Vision"
SEED = 20261208
GAME_FRAMES = 110
NON_GAME_FRAMES = 40
MIN_CHAPTER_MS = 60_000
CANDIDATE_COUNT = 8
LETTERS = "ABCDEFGH"
# chapter labels that mean "no gameplay on screen"
NON_GAME_WORDS = ("雑談", "オープニング", "opening", "エンディング", "ending", "待機", "挨拶", "スパチャ", "感想", "フリートーク", "自己紹介")
# (model, image detail) arms; prices are USD per 1M tokens (input, output) as of 2026-12-08
ARMS = [("gpt-5.4-nano", "low"), ("gpt-5.4-nano", "high"), ("gpt-5.4-mini", "low"), ("gpt-5.4-mini", "high"), ("gpt-5.4-mini", "low@320"), ("gpt-5.4-mini", "low@160")]
FRAME_WIDTH = 768
# JPEG quality of the simulated storyboard thumbnails (YouTube sheets are compressed, too)
THUMBNAIL_QUALITY = 70
PRICES = {"gpt-5.4-nano": (0.20, 1.25), "gpt-5.4-mini": (0.75, 4.50)}
SYSTEM_PROMPT = "You label one frame from a Japanese game live stream. Decide which candidate game is being played on screen. " "Answer NON_GAME if the frame shows no gameplay (only the streamer or avatar talking, a waiting or ending screen, a desktop). " "Answer OTHER_GAME if a game is clearly being played but it is none of the candidates. Use only what is visible."


def build_sample() -> None:
    """Draws GAME frames (card and title agree) and NON_GAME frames (talk chapters), extracts them, and writes Sample.json."""
    context = Context()
    resolver = AttributionStage(context.collection, context.attribution, Path("Config")).learn_games()
    titles = {g.game_id: g.canonical_title_ja for g in resolver.games}
    title_extractor = TitleEvidenceExtractor(resolver)
    videos = [v for v in context.collection.list_videos([VideoState.ENDED, VideoState.CHAT_FETCHED, VideoState.NORMALIZED, VideoState.ATTRIBUTED]) if v.duration_ms and v.duration_ms >= 20 * 60_000]
    card_counts: dict[str, Counter[str]] = defaultdict(Counter)
    global_counts: Counter[str] = Counter()
    for video in videos:
        if video.game_card_channel_id:
            card_counts[video.channel_id][f"yt:{video.game_card_channel_id}"] += 1
            global_counts[f"yt:{video.game_card_channel_id}"] += 1
    rng = random.Random(SEED)
    agreeing = [v for v in videos if v.game_card_channel_id and f"yt:{v.game_card_channel_id}" in {e.game_id for e in title_extractor.extract(v)}]
    rng.shuffle(agreeing)
    items: list[dict[str, Any]] = []
    for video in agreeing[:GAME_FRAMES]:
        duration = video.duration_ms or 0
        offset_s = int(duration * rng.uniform(0.3, 0.8)) // 1000
        items.append(_item(video, f"yt:{video.game_card_channel_id}", "", offset_s, card_counts, global_counts, titles, rng))
    talk: list[tuple[Video, int, str]] = []
    for video in videos:
        chapters = ChapterEvidenceExtractor.parse_chapters(video.description)
        if not chapters:
            continue
        ends = [start for start, _ in chapters[1:]] + [video.duration_ms or 0]
        for (start, label), end in zip(chapters, ends, strict=True):
            if end - start >= MIN_CHAPTER_MS and any(word in label.casefold() for word in NON_GAME_WORDS):
                talk.append((video, (start + end) // 2000, label))
    rng.shuffle(talk)
    seen: set[str] = set()
    for video, offset_s, label in talk:
        if video.video_id in seen or len(seen) >= NON_GAME_FRAMES:
            continue
        seen.add(video.video_id)
        items.append(_item(video, "NON_GAME", label, offset_s, card_counts, global_counts, titles, rng))
    OUT_DIR.joinpath("Frames").mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for done in pool.map(_extract_frame, items):
            print(done, flush=True)
    kept = [i for i in items if OUT_DIR.joinpath("Frames", _frame_name(i)).exists()]
    OUT_DIR.joinpath("Sample.json").write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"items={len(items)} frames={len(kept)} truth={Counter('NON_GAME' if i['truth'] == 'NON_GAME' else 'GAME' for i in kept)}")


def _item(video: Video, truth: str, chapter: str, offset_s: int, card_counts: dict[str, Counter[str]], global_counts: Counter[str], titles: dict[str, str], rng: random.Random) -> dict[str, Any]:
    """One frame to label, with up to 8 shuffled candidates: card, the channel's usual games, then common games."""
    required = [f"yt:{video.game_card_channel_id}"] if video.game_card_channel_id else []
    usual = [g for g, _ in card_counts[video.channel_id].most_common(3) if g not in required]
    fillers = [g for g, _ in global_counts.most_common(40) if g not in required and g not in usual]
    rng.shuffle(fillers)
    candidates = (required + usual + fillers)[:CANDIDATE_COUNT]
    rng.shuffle(candidates)
    return {"video_id": video.video_id, "channel_id": video.channel_id, "title": video.title, "truth": truth, "chapter": chapter, "offset_s": offset_s, "candidates": [{"game_id": g, "title": titles.get(g, g)} for g in candidates]}


def _extract_frame(item: dict[str, Any]) -> str:
    """Downloads a 2-second 480p clip with yt-dlp (direct googlevideo URLs return 403 to ffmpeg) and grabs its first frame."""
    target = OUT_DIR / "Frames" / _frame_name(item)
    if target.exists():
        return f"{target.name}: cached"
    clip_dir = OUT_DIR / "Clips"
    clip_dir.mkdir(parents=True, exist_ok=True)
    options = {"format": "bv*[height<=480]", "quiet": True, "no_warnings": True, "outtmpl": str(clip_dir / f"{target.stem}.%(ext)s"), "download_ranges": download_range_func([], [(item["offset_s"], item["offset_s"] + 2)])}
    started = time.monotonic()
    try:
        with YoutubeDL(options) as downloader:
            downloader.download([f"https://www.youtube.com/watch?v={item['video_id']}"])
    except Exception as error:  # noqa: BLE001 - members-only or removed videos are skipped
        return f"{item['video_id']}: skipped ({type(error).__name__})"
    clips = sorted(clip_dir.glob(f"{target.stem}.*"))
    if not clips:
        return f"{target.name}: no clip"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(clips[0]), "-frames:v", "1", "-vf", "scale=768:-2", "-q:v", "4", "-y", str(target)], timeout=60, check=False)
    for clip in clips:
        clip.unlink()
    return f"{target.name}: {'ok' if target.exists() else 'failed'} {time.monotonic() - started:.1f}s"


def classify() -> None:
    """Runs every arm on every frame (resumable) and appends to Results.jsonl."""
    load_dotenv(".env")
    key = os.environ["OPENAI_API_KEY"]
    items = json.loads(OUT_DIR.joinpath("Sample.json").read_text(encoding="utf-8"))
    results_path = OUT_DIR / "Results.jsonl"
    done = {(r["model"], r["detail"], r["frame"]) for r in _read_results()} if results_path.exists() else set()
    jobs = [(model, detail, item) for model, detail in ARMS for item in items if (model, detail, _frame_name(item)) not in done]
    print(f"jobs={len(jobs)}", flush=True)
    spent = 0.0
    with httpx.Client(timeout=120, headers={"Authorization": f"Bearer {key}"}) as client, ThreadPoolExecutor(max_workers=6) as pool, results_path.open("a", encoding="utf-8") as out:
        for record in pool.map(lambda job: _call(client, *job), jobs):
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            out.flush()
            spent += record.get("cost_usd", 0.0)
    # every vision spend goes into the CostTracker ledger, so the daemon's budget sees it
    build_cost_tracker(Context()).record(spent, to_spend_day(datetime.now(UTC)))
    print(f"spent=${spent:.4f}")


def _frame_name(item: dict[str, Any]) -> str:
    """File name of an item's frame."""
    return f"{item['video_id']}_{item['offset_s']}.jpg"


def _call(client: httpx.Client, model: str, detail: str, item: dict[str, Any]) -> dict[str, Any]:
    """One Responses API call with a candidate-constrained JSON schema."""
    letters = LETTERS[: len(item["candidates"])]
    listing = "\n".join(f"{letter}: {c['title']}" for letter, c in zip(letters, item["candidates"], strict=True))
    image = base64.b64encode(_load_image(item, detail)).decode()
    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string", "enum": [*letters, "NON_GAME", "OTHER_GAME"]}, "scene": {"type": "string", "enum": ["gameplay", "menu_or_loading", "talking_or_waiting", "other"]}, "confidence": {"type": "number"}},
        "required": ["answer", "scene", "confidence"],
        "additionalProperties": False,
    }
    body = {
        "model": model,
        "reasoning": {"effort": "none"},
        "max_output_tokens": 200,
        "input": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": [{"type": "input_text", "text": f"Stream title: {item['title']}\nCandidates:\n{listing}"}, {"type": "input_image", "image_url": f"data:image/jpeg;base64,{image}", "detail": detail.split("@")[0]}]},
        ],
        "text": {"format": {"type": "json_schema", "name": "frame_label", "strict": True, "schema": schema}},
    }
    started = time.monotonic()
    for attempt in range(4):
        response = client.post("https://api.openai.com/v1/responses", json=body)
        if response.status_code == 429 or response.status_code >= 500:
            time.sleep(2**attempt * 5)
            continue
        break
    record: dict[str, Any] = {"model": model, "detail": detail, "frame": _frame_name(item), "truth": item["truth"], "status": response.status_code, "seconds": round(time.monotonic() - started, 2)}
    if response.status_code != 200:
        return record | {"error": response.text[:300]}
    payload = response.json()
    text = next(c["text"] for o in payload["output"] if o.get("type") == "message" for c in o["content"] if c.get("type") == "output_text")
    parsed = json.loads(text)
    answer = parsed["answer"]
    predicted = item["candidates"][letters.index(answer)]["game_id"] if answer in letters else answer
    usage = payload.get("usage", {})
    price_in, price_out = PRICES[model]
    cost = usage.get("input_tokens", 0) * price_in / 1e6 + usage.get("output_tokens", 0) * price_out / 1e6
    return record | {"predicted": predicted, "scene": parsed["scene"], "confidence": parsed["confidence"], "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"), "cost_usd": cost}


def _load_image(item: dict[str, Any], detail: str) -> bytes:
    """Returns the frame JPEG; for "low@<width>" arms, shrunk to that width, recompressed and enlarged back to 768 px."""
    raw = OUT_DIR.joinpath("Frames", _frame_name(item)).read_bytes()
    if "@" not in detail:
        return raw
    width = int(detail.split("@")[1])
    image = Image.open(io.BytesIO(raw)).convert("RGB")
    small = image.resize((width, round(image.height * width / image.width)), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    small.save(buffer, "JPEG", quality=THUMBNAIL_QUALITY)
    thumbnail = Image.open(io.BytesIO(buffer.getvalue()))
    enlarged = thumbnail.resize((FRAME_WIDTH, round(thumbnail.height * FRAME_WIDTH / thumbnail.width)), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    enlarged.save(out, "JPEG", quality=90)
    return out.getvalue()


def _read_results() -> list[dict[str, Any]]:
    """All result records."""
    return [json.loads(line) for line in OUT_DIR.joinpath("Results.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]


def score() -> None:
    """Prints accuracy, NON_GAME precision/recall, tokens and cost per arm as a Markdown table."""
    records = [r for r in _read_results() if r["status"] == 200]
    print("| model | detail | n | accuracy | game frames: correct game | NON_GAME recall | NON_GAME precision | input tokens/frame | USD per 1,000 frames | s/call |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for model, detail in ARMS:
        arm = [r for r in records if r["model"] == model and r["detail"] == detail]
        if not arm:
            continue
        games = [r for r in arm if r["truth"] != "NON_GAME"]
        non_game = [r for r in arm if r["truth"] == "NON_GAME"]
        said_non_game = [r for r in arm if r["predicted"] == "NON_GAME"]
        accuracy = sum(r["predicted"] == r["truth"] for r in arm) / len(arm)
        game_accuracy = sum(r["predicted"] == r["truth"] for r in games) / max(len(games), 1)
        recall = sum(r["predicted"] == "NON_GAME" for r in non_game) / max(len(non_game), 1)
        precision = sum(r["truth"] == "NON_GAME" for r in said_non_game) / max(len(said_non_game), 1)
        tokens = sum(r["input_tokens"] or 0 for r in arm) / len(arm)
        cost = sum(r["cost_usd"] for r in arm) / len(arm) * 1000
        seconds = sum(r["seconds"] for r in arm) / len(arm)
        print(f"| {model} | {detail} | {len(arm)} | {accuracy:.3f} | {game_accuracy:.3f} ({len(games)}) | {recall:.3f} ({len(non_game)}) | {precision:.3f} | {tokens:.0f} | {cost:.2f} | {seconds:.1f} |")
    errors = Counter((r["model"], r["detail"], r["status"]) for r in _read_results() if r["status"] != 200)
    print(f"\nerrors: {dict(errors)}  total cost: ${sum(r.get('cost_usd', 0) for r in records):.3f}")
    wrong = Counter((r["model"], r["detail"], "OTHER_GAME" if r["predicted"] == "OTHER_GAME" else "NON_GAME" if r["predicted"] == "NON_GAME" else "wrong candidate") for r in records if r["predicted"] != r["truth"])
    print(f"error kinds: {dict(wrong)}")


if __name__ == "__main__":
    {"sample": build_sample, "classify": classify, "score": score}[sys.argv[1]]()

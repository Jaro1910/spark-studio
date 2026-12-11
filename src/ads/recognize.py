from __future__ import annotations

import argparse
import json
import re
import sys
import traceback
from pathlib import Path

from src.ads import ai, media, sources, store
from src.ads.transcribe import Transcriber
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop

PHASE = "AD2"

SYSTEM = (
    "You help prepare an advertisement by examining one material supplied by the client. "
    "Describe only what is actually present in the material; never add facts that are not "
    "visible, audible or written in it. Write every description in {lang}. Quote text from "
    "the material exactly as it appears, in its original language. Respond with a JSON object only."
)

CONTEXT = """CLIENT'S TASK FOR THE AD:
{task}

CLIENT'S NOTE ABOUT THIS MATERIAL: {note}
MATERIAL: {name}
"""

IMAGE_PROMPT = CONTEXT + """IMAGE SIZE: {w}x{h} px

Examine the image. Return JSON:
{{"what_it_shows": "<what the image shows>",
  "product": "<the product visible in the image and exactly how it looks, or empty>",
  "visible_text": "<every readable text in the image, verbatim>",
  "people": "<people in the image and how they look, or empty>",
  "setting": "<place, background, light>",
  "quality": "<technical quality and anything that limits its use>",
  "role_for_ad": "<what this material can be used for when making the ad, in your own words>",
  "usable_as_product_reference": true,
  "reference_notes": "<why it can or cannot serve as a faithful reference of the product>"}}"""

VIDEO_PROMPT = CONTEXT + """VIDEO: {duration:.1f} s. You see ALL of it: {sheet_count} contact sheet(s), frames in
chronological order (left to right, top to bottom), a frame every {step:.2f} s, each frame shows its
time in seconds. Together the sheets cover the whole video:
{ranges}
SPEECH IN THE VIDEO (transcript with times, may be empty):
{speech}

Describe the whole video up to its last second. Split it into events where the action really
changes; use the frame times for start and end. Return JSON:
{{"summary": "<what the whole video shows>",
  "events": [{{"start": 0.0, "end": 0.0,
              "what_happens": "<what happens>",
              "product_visible": true,
              "what_it_demonstrates": "<what this event shows about the product, or empty>",
              "usable_for_ad": true,
              "notes": "<quality or anything that matters for using this fragment>"}}],
  "speech_summary": "<what is said, or empty>",
  "quality": "<overall technical quality>",
  "role_for_ad": "<what this material can be used for when making the ad>"}}"""

TEXT_PROMPT = CONTEXT + """SOURCE TYPE: {source}
{part}TEXT:
<<<
{text}
>>>

Read the text. Return JSON:
{{"summary": "<what the text says that matters for an ad>",
  "names": ["<brand, product and company names mentioned>"],
  "claims": [{{"claim": "<a statement about the product or brand>",
              "quote": "<the exact fragment of the text that states it, copied verbatim>"}}],
  "other_useful": "<anything else useful for making the ad: audience, tone, prices, offers, contact>"}}"""

MERGE_PROMPT = """These are summaries of consecutive parts of one {source} ({name}).
{parts}

Combine them into one summary of the whole source. Return JSON:
{{"summary": "<summary of the whole source>", "other_useful": "<combined other useful information>"}}"""


def _cfg() -> dict:
    return load_config().get("ads_media") or {}


def _system() -> str:
    return SYSTEM.format(lang=ai.working_language())


def _context(task: dict, m: dict) -> dict:
    return {"task": task["task"] or "(no task written yet)", "note": m.get("note") or "-",
            "name": m.get("original_name") or m.get("url") or m["id"]}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def transcript_path(episode_id: str, mid: str) -> Path:
    return store.recognition_dir(episode_id, mid) / "transcript.json"


def run_transcriptions(episode_id: str, targets: list[dict]) -> dict[str, str]:
    errors: dict[str, str] = {}
    need = []
    for m in targets:
        if m["kind"] == "audio":
            need.append(m)
        elif m["kind"] == "video" and media.probe(store.material_path(episode_id, m))["has_audio"]:
            need.append(m)
    if not need:
        return errors
    tr = Transcriber()
    try:
        for m in need:
            try:
                src = store.material_path(episode_id, m)
                wav = media.extract_audio(src, store.recognition_dir(episode_id, m["id"]) / "audio16k.wav")
                print(f"[{PHASE}] {m['id']} transkrypcja…", flush=True)
                result = tr.transcribe(wav)
                path = transcript_path(episode_id, m["id"])
                path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"[{PHASE}] {m['id']} mowa: {len(result['segments'])} fragmentów, język {result['language']}",
                      flush=True)
            except PipelineStopError as exc:
                errors[m["id"]] = str(exc.report.reason)
            except Exception as exc:
                errors[m["id"]] = f"transkrypcja: {exc}"
    finally:
        tr.close()
    return errors


def _read_transcript(episode_id: str, mid: str) -> dict | None:
    path = transcript_path(episode_id, mid)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def recognize_image(episode_id: str, task: dict, m: dict) -> tuple[dict, dict]:
    d = store.recognition_dir(episode_id, m["id"])
    info = media.image_for_model(store.material_path(episode_id, m), d / "for_model.jpg",
                                 int(_cfg().get("image_max_side", 1536)))
    result = ai.ask_json("vlm", IMAGE_PROMPT.format(**_context(task, m), w=info["width"], h=info["height"]),
                         _system(), episode_id=episode_id, images=[str(d / "for_model.jpg")],
                         tag=f"{m['id']}_image", phase=PHASE)
    return result, info


def recognize_video(episode_id: str, task: dict, m: dict) -> tuple[dict, dict]:
    cfg = _cfg()
    src = store.material_path(episode_id, m)
    d = store.recognition_dir(episode_id, m["id"])
    info = media.probe(src)
    total = info["duration"]
    step = max(float(cfg.get("video_sample_every_s", 1.0)), total / max(1, int(cfg.get("video_max_frames", 120))))
    samples = media.sample_frames(src, d / "frames", step, int(cfg.get("video_frame_width", 384)))
    media.check_coverage(samples, total, step, m.get("original_name") or m["id"])
    sheets = media.contact_sheets(samples, d, int(cfg.get("video_sheet_cols", 4)), int(cfg.get("video_sheet_rows", 3)))
    print(f"[{PHASE}] {m['id']} {total:.1f} s, klatek {len(samples)} (0.0-{samples[-1][0]:.1f} s), "
          f"wszystkie {len(sheets)} arkuszy w jednym zapytaniu:", flush=True)
    for s in sheets:
        print(f"[{PHASE}]   {s['file']}: {s['start']:.1f}-{s['end']:.1f} s", flush=True)
    transcript = _read_transcript(episode_id, m["id"])
    speech = "\n".join(f"  {s['start']:.1f}-{s['end']:.1f} s: {s['text']}"
                       for s in (transcript or {}).get("segments", [])) or "  (none)"
    ranges = "\n".join(f"  sheet {i}: {s['start']:.1f}-{s['end']:.1f} s" for i, s in enumerate(sheets, start=1))
    result = ai.ask_json("vlm", VIDEO_PROMPT.format(**_context(task, m), duration=total, sheet_count=len(sheets),
                                                    step=step, ranges=ranges, speech=speech),
                         _system(), episode_id=episode_id, images=[str(d / s["file"]) for s in sheets],
                         tag=f"{m['id']}_video", phase=PHASE)
    events = []
    for e in result.get("events") or []:
        try:
            a, b = max(0.0, float(e.get("start"))), min(total, float(e.get("end")))
        except (TypeError, ValueError):
            continue
        if b > a:
            events.append({**e, "start": round(a, 2), "end": round(b, 2)})
    result["events"] = sorted(events, key=lambda e: e["start"])
    frames = {f"{t:.2f}": f"frames/{p.name}" for t, p in samples}
    facts = {"duration": round(total, 2), "width": info["width"], "height": info["height"],
             "has_audio": info["has_audio"], "sample_every_s": round(step, 3), "frames": frames,
             "sheets": sheets, "transcript": transcript}
    print(f"[{PHASE}] {m['id']} zdarzeń: {len(result['events'])} | {str(result.get('summary') or '')[:160]}",
          flush=True)
    return result, facts


def recognize_audio(episode_id: str, task: dict, m: dict) -> tuple[dict, dict]:
    transcript = _read_transcript(episode_id, m["id"])
    duration = media.audio_duration(store.material_path(episode_id, m))
    facts = {"duration": round(duration, 2), "language": (transcript or {}).get("language"),
             "transcript": transcript}
    return {"transcript": (transcript or {}).get("text", "")}, facts


def _chunks(text: str, size: int) -> list[str]:
    if len(text) <= size:
        return [text]
    parts, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        cut = text.rfind("\n", start + size // 2, end) if end < len(text) else end
        end = cut if cut > start else end
        parts.append(text[start:end])
        start = end
    return parts


def recognize_text(episode_id: str, task: dict, m: dict) -> tuple[dict, dict]:
    d = store.recognition_dir(episode_id, m["id"])
    d.mkdir(parents=True, exist_ok=True)
    if m["kind"] == "url":
        got, source = sources.page_text(m["url"]), "web page"
    else:
        got, source = sources.document_text(store.material_path(episode_id, m)), "document"
    text = got["text"]
    if not text.strip():
        hard_stop(PHASE, "tekst", m["id"], "materiał nie zawiera tekstu do odczytania (np. PDF ze skanem)")
    (d / "text.txt").write_text(text, encoding="utf-8")
    size = int(load_config()["ads_llm"].get("max_chunk_chars", 40000))
    chunks = _chunks(text, size)
    print(f"[{PHASE}] {m['id']} tekst: {len(text)} znaków, części: {len(chunks)}", flush=True)
    partial = []
    for i, chunk in enumerate(chunks, start=1):
        part = f"PART {i} OF {len(chunks)}\n" if len(chunks) > 1 else ""
        partial.append(ai.ask_json("llm", TEXT_PROMPT.format(**_context(task, m), source=source, part=part,
                                                            text=chunk),
                                   _system(), episode_id=episode_id, tag=f"{m['id']}_text{i}", phase=PHASE))
    names: list[str] = []
    claims: list[dict] = []
    seen = set()
    normalized = _norm(text)
    for p in partial:
        for n in p.get("names") or []:
            if str(n).strip() and str(n).strip() not in names:
                names.append(str(n).strip())
        for c in p.get("claims") or []:
            quote = str(c.get("quote") or "").strip()
            key = _norm(quote) or _norm(c.get("claim"))
            if not key or key in seen:
                continue
            seen.add(key)
            claims.append({"claim": str(c.get("claim") or "").strip(), "quote": quote,
                           "quote_found": bool(quote) and _norm(quote) in normalized})
    if len(partial) > 1:
        merged = ai.ask_json("llm", MERGE_PROMPT.format(
            source=source, name=_context(task, m)["name"],
            parts="\n".join(f"PART {i}: {p.get('summary', '')}\nOTHER: {p.get('other_useful', '')}"
                            for i, p in enumerate(partial, start=1))),
            _system(), episode_id=episode_id, tag=f"{m['id']}_merge", phase=PHASE)
    else:
        merged = partial[0]
    result = {"summary": merged.get("summary", ""), "names": names, "claims": claims,
              "other_useful": merged.get("other_useful", "")}
    missing = sum(1 for c in claims if not c["quote_found"])
    print(f"[{PHASE}] {m['id']} twierdzeń: {len(claims)} (cytat nieodnaleziony w tekście: {missing})", flush=True)
    facts = {"title": got.get("title"), "text_file": "text.txt", "text_chars": len(text),
             "chunks": len(chunks), "fetch_method": got.get("method"), "pages": got.get("pages")}
    return result, facts


RECOGNIZERS = {"image": recognize_image, "video": recognize_video, "audio": recognize_audio,
               "document": recognize_text, "url": recognize_text}


def run(episode_id: str, only: list[str] | None = None, force: bool = False) -> int:
    task = store.read_task(episode_id)
    if not task["materials"]:
        hard_stop(PHASE, "materiały", None, "odcinek nie ma materiałów — dodaj je w karcie 1")
    targets = []
    for m in task["materials"]:
        if only and m["id"] not in only:
            continue
        done = (store.read_recognition(episode_id, m["id"]) or {}).get("status") == "done"
        if done and not force and not only:
            print(f"[{PHASE}] {m['id']} już rozpoznany — pomijam", flush=True)
            continue
        targets.append(m)
    if not targets:
        print(f"[{PHASE}] nic do zrobienia", flush=True)
        return 0
    print(f"[{PHASE}] materiały do rozpoznania: {', '.join(m['id'] for m in targets)} | "
          f"VLM: {ai.model_name('vlm', episode_id)} | LLM: {ai.model_name('llm', episode_id)}", flush=True)

    errors = run_transcriptions(episode_id, targets)
    failed = 0
    for m in targets:
        base = {"material_id": m["id"], "kind": m["kind"], "note_used": m.get("note", ""),
                "generated_at": store.now()}
        if m["id"] in errors:
            store.write_recognition(episode_id, m["id"], {**base, "status": "error", "error": errors[m["id"]]})
            print(f"[{PHASE}] {m['id']} BŁĄD: {errors[m['id']]}", flush=True)
            failed += 1
            continue
        slot = "vlm" if m["kind"] in ("image", "video") else "llm"
        try:
            print(f"[{PHASE}] {m['id']} ({m['kind']}) {m.get('original_name') or m.get('url')}", flush=True)
            result, facts = RECOGNIZERS[m["kind"]](episode_id, task, m)
            store.write_recognition(episode_id, m["id"], {**base, "status": "done", "model":
                                    ai.model_name(slot, episode_id), "result": result, "facts": facts})
        except PipelineStopError as exc:
            store.write_recognition(episode_id, m["id"], {**base, "status": "error", "error": str(exc.report.reason)})
            print(f"[{PHASE}] {m['id']} BŁĄD: {exc}", flush=True)
            failed += 1
        except Exception as exc:
            store.write_recognition(episode_id, m["id"], {**base, "status": "error", "error": str(exc)})
            print(f"[{PHASE}] {m['id']} BŁĄD: {exc}\n{traceback.format_exc()}", flush=True)
            failed += 1
    print(f"[{PHASE}] koniec — rozpoznano: {len(targets) - failed}, błędów: {failed}", flush=True)
    return 1 if failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Reklamy — karta 2: rozpoznanie materiałów")
    parser.add_argument("episode_id")
    parser.add_argument("--only", action="append", default=[], help="id materiału (można powtórzyć)")
    parser.add_argument("--force", action="store_true", help="rozpoznaj ponownie także gotowe")
    args = parser.parse_args()
    try:
        code = run(args.episode_id, args.only or None, args.force)
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)
    sys.exit(code)


if __name__ == "__main__":
    main()

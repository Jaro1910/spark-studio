from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from src.common.config import ACTIVE_ID_VAR, OVERRIDE_FILENAME, get_output_root

_PL_TRANSLITERATION = {
    "ł": "l", "Ł": "L",
}


def slugify(title: str) -> str:
    text = title
    for src_char, dst_char in _PL_TRANSLITERATION.items():
        text = text.replace(src_char, dst_char)

    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))

    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    return text or "untitled"


def make_podcast_id(title: str, now: datetime | None = None) -> str:
    now = now or datetime.now()
    timestamp = now.strftime("%Y%m%d_%H%M%S")
    return f"{timestamp}_{slugify(title)}"


@dataclass(frozen=True)
class PodcastPaths:

    podcast_id: str
    root: Path

    @property
    def raw_dir(self) -> Path:
        return self.root / "raw"

    @property
    def scenario_dir(self) -> Path:
        return self.root / "scenario"

    @property
    def keyframes_dir(self) -> Path:
        return self.root / "keyframes"

    @property
    def embeds_dir(self) -> Path:
        return self.root / "embeds"

    @property
    def audio_dir(self) -> Path:
        return self.root / "audio"

    @property
    def clips_dir(self) -> Path:
        return self.root / "clips"

    @property
    def final_dir(self) -> Path:
        return self.root / "final"


    @property
    def source_json(self) -> Path:
        return self.raw_dir / "source.json"

    @property
    def meta_json(self) -> Path:
        return self.raw_dir / "meta.json"

    def source_original(self, extension: str) -> Path:
        return self.raw_dir / f"source_original.{extension.lstrip('.')}"

    @property
    def scenario_json(self) -> Path:
        return self.scenario_dir / "scenario.json"

    @property
    def scenes_json(self) -> Path:
        return self.scenario_dir / "scenes.json"

    @property
    def characters_json(self) -> Path:
        return self.scenario_dir / "characters.json"

    @property
    def char_a_png(self) -> Path:
        return self.keyframes_dir / "char_a.png"

    @property
    def char_b_png(self) -> Path:
        return self.keyframes_dir / "char_b.png"

    @property
    def char_studio_png(self) -> Path:
        return self.keyframes_dir / "char_studio.png"

    def scene_png(self, scene_index: int) -> Path:
        return self.raw_dir / f"scene_{scene_index:04d}.png"

    def scene_subscene_png(self, scene_index: int, subscene_index: int) -> Path:
        return self.raw_dir / f"scene_{scene_index:04d}_{subscene_index}.png"

    @property
    def final_video(self) -> Path:
        return self.final_dir / f"{self.podcast_id}_720p.mp4"

    @property
    def final_video_narration(self) -> Path:
        return self.final_dir / f"{self.podcast_id}_rolka.mp4"

    @property
    def config_override_yaml(self) -> Path:
        return self.root / OVERRIDE_FILENAME

    def audio_wav(self, turn_index: int, speaker: str) -> Path:
        return self.audio_dir / f"{turn_index}{speaker}.wav"

    def audio_meta_json(self, turn_index: int, speaker: str) -> Path:
        return self.audio_dir / f"{turn_index}{speaker}_meta.json"

    def scene_audio_wav(self, scene_index: int) -> Path:
        return self.audio_dir / f"scene_{scene_index:04d}.wav"

    def scene_audio_meta_json(self, scene_index: int) -> Path:
        return self.audio_dir / f"scene_{scene_index:04d}_meta.json"

    def clip_mp4(self, turn_index: int, speaker: str, clip_index: int) -> Path:
        return self.clips_dir / f"{turn_index}{speaker}_{clip_index}.mp4"

    def scene_clip_mp4(self, scene_index: int, fragment_index: int) -> Path:
        return self.clips_dir / f"scene_{scene_index:04d}_{fragment_index}.mp4"

    def embed_pt(self, chunk_id: str, n: int) -> Path:
        return self.embeds_dir / f"{chunk_id}_{n}.pt"

    def scene_embed_pt(self, scene_index: int, fragment_index: int) -> Path:
        return self.embeds_dir / f"scene_{scene_index:04d}_{fragment_index}.pt"

    def all_dirs(self) -> list[Path]:
        return [
            self.raw_dir,
            self.scenario_dir,
            self.keyframes_dir,
            self.embeds_dir,
            self.audio_dir,
            self.clips_dir,
            self.final_dir,
        ]

    def create_tree(self) -> None:
        for d in self.all_dirs():
            d.mkdir(parents=True, exist_ok=True)


def new_podcast_paths(title: str, now: datetime | None = None) -> PodcastPaths:
    podcast_id = make_podcast_id(title, now=now)
    root = get_output_root() / podcast_id
    return PodcastPaths(podcast_id=podcast_id, root=root)


def existing_podcast_paths(podcast_id: str) -> PodcastPaths:
    os.environ[ACTIVE_ID_VAR] = podcast_id
    root = get_output_root() / podcast_id
    return PodcastPaths(podcast_id=podcast_id, root=root)
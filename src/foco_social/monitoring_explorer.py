"""Adaptador del script original de BERTopic Explorer."""

import csv
import importlib.util
import runpy
from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import TypeAdapter

from foco_social.monitoring_actions import ExplorerTopic

EXPLORER_SCRIPT = Path(".agents/skills/bertopic-explorer/scripts/topic_modeling.py")
EXPLORER_CAPABILITY = "monitoring_bertopic_explorer"


def explorer_available() -> bool:
    return EXPLORER_SCRIPT.is_file() and all(
        importlib.util.find_spec(module) is not None for module in ("bertopic", "peft", "pyarrow")
    )


def explore_topics(texts: list[str]) -> list[ExplorerTopic]:
    script = EXPLORER_SCRIPT.resolve(strict=True)
    with TemporaryDirectory(prefix="foco-explorer-") as directory:
        input_path = Path(directory) / "messages.csv"
        with input_path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["id", "text"])
            writer.writerows(enumerate(texts))
        runpy.run_path(str(script))["cmd_run"](
            Namespace(
                input=str(input_path),
                out_dir=directory,
                text_col="text",
                id_col="id",
                sample=None,
                seed=42,
                slow=False,
            )
        )
        topics = TypeAdapter(list[ExplorerTopic]).validate_json(
            (Path(directory) / "topics_summary.json").read_bytes()
        )
        if sum(topic.count for topic in topics) != len(texts) or len(
            {topic.topic_id for topic in topics}
        ) != len(topics):
            raise ValueError("BERTopic Explorer devolvió una cobertura inconsistente.")
        return topics

import asyncio
import json

import pytest
import sxpb
from sxpb_llm import parse_code_blocks

from paludoro.agent_pipeline import AgentPipeline
from paludoro.prompt import build_prompt
from paludoro.state import PaludoroSession
from test.parse_fixup_test import execute, setup

SOURCE = " \tfirst  \r\nsecond\v\f\r\n\n "


def test_artifact_text_survives_defaults_save_reload_and_rollback():
    session = PaludoroSession(default_artifacts={"note.txt": SOURCE})
    session.reset()
    assert session.artifacts["note.txt"] == SOURCE
    session.save_artifact("note.txt", SOURCE + " ", turn=1)

    restored = PaludoroSession(default_artifacts=session.default_artifacts)
    restored.from_dict(json.loads(json.dumps(session.to_dict())))
    assert restored.artifacts["note.txt"] == SOURCE + " "
    assert [r.content for r in restored.revisions_for("note.txt")] == [
        SOURCE,
        SOURCE + " ",
    ]
    restored.rollback_turn(1)
    assert restored.artifacts["note.txt"] == SOURCE


def test_whitespace_only_edits_are_not_noops():
    session = PaludoroSession()
    values = ["note", "note ", "note\n"]
    for content in values:
        session.save_artifact("note.txt", content)
        session.save_artifact("note.txt", content)
    assert [r.content for r in session.revisions_for("note.txt")] == values


def test_legacy_default_detection_does_not_rewrite_loaded_text():
    session = PaludoroSession(default_artifacts={"note.txt": SOURCE})
    old_content = SOURCE.strip()  # The historical writer trimmed its defaults.
    session.from_dict(
        {
            "artifacts": {"note.txt": old_content},
            "artifact_versions": {"note.txt": [[old_content, 0]]},
        }
    )
    assert session.artifacts["note.txt"] == old_content
    (revision,) = session.revisions_for("note.txt")
    assert revision.source == "default" and revision.content == old_content
    assert session.default_artifacts["note.txt"] == SOURCE


@pytest.mark.parametrize(
    "content",
    [
        "  note\t\n\n",
        "  note\t",
        " \t\n ",
        "",
        "```sxpb > other.sxpb\n(x 1)\n```\n````",
    ],
)
def test_prompt_preserves_text_and_only_supplies_a_missing_final_lf(content):
    session = PaludoroSession()
    session.save_artifact("note.txt", content)
    prompt = build_prompt(session, instruction="", input_artipaths=["note.txt"])
    prose, block = parse_code_blocks(prompt)
    assert prose.content == "### Artifacts\n"
    assert (block.operation, block.filepath) == ("<", "note.txt")
    expected = content + "\n" if content and not content.endswith("\n") else content
    assert block.content == expected
    assert session.artifacts["note.txt"] == content


def test_prompt_preserves_instruction_text():
    assert build_prompt(PaludoroSession(), instruction=SOURCE) == SOURCE + "\n"


@pytest.mark.parametrize("content", [SOURCE, " \t\n"])
def test_transcript_preserves_artifact_text(content):
    session = PaludoroSession()
    session.save_artifact("note.txt", content)
    config = {
        "agent_dict": {
            "transcript": {
                "generate_as": {
                    "transcript": {
                        "expose": "history.sxpb",
                        "remote_by_artipath": {"note.txt": {"name": "User"}},
                    }
                }
            }
        }
    }
    changed = asyncio.run(AgentPipeline(config, session).run_agent("transcript"))
    assert changed == ["history.sxpb"]
    saved = sxpb.loads(session.artifacts["history.sxpb"])
    assert isinstance(saved, dict)
    assert saved["history"] == [{"User": content}]


def test_generated_plain_text_keeps_the_complete_body_and_noop_detection():
    session, pipeline = setup(("note.txt",))
    content = " \tkeep this  \n\n"
    response = f"```text > note.txt\n{content}```"
    changed, _ = execute(pipeline, [response])
    assert changed == ["note.txt"]
    assert session.artifacts["note.txt"] == content
    changed, _ = execute(pipeline, [response])
    assert changed == []
    (revision,) = session.revisions_for("note.txt")
    assert revision.content == content

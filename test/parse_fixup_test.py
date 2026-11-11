import asyncio
from copy import deepcopy
import json
from unittest.mock import AsyncMock, patch

import pytest
import sxpb

from paludoro.agent_pipeline import AgentPipeline, _retry_view
from paludoro.state import PaludoroSession
from sxpb_llm.block_parse import parse_code_blocks


def setup(exposes=("answer.sxpb",), default_artifacts=None):
    session = PaludoroSession(default_artifacts=default_artifacts or {})
    session.save_artifact("input.sxpb", "(dummy)")
    config = {
        "agent_dict": {
            "test": {
                "generate_as": {"text": {"model": {"api_url": "mock"}}},
                "prompt_as": {"remote": "input.sxpb"},
                "remotes": ["input.sxpb", "answer.sxpb"],
                "exposes": list(exposes),
            }
        }
    }
    return session, AgentPipeline(config, session, turn_id=1)


def execute(pipeline, responses):
    replies = iter(responses)
    requests = []

    async def call(*args, **kwargs):
        requests.append(deepcopy(args[1]))
        return next(replies)

    async def run():
        with patch("paludoro.agent_pipeline.call_api", new=AsyncMock(side_effect=call)):
            return await pipeline.run_agent("test")

    return asyncio.run(run()), requests


def retry_blocks(messages):
    text = messages[-2]["content"].split("\n", 1)[1]
    data = sxpb.loads(text)
    assert isinstance(data, dict)
    return data["blocks"]


@pytest.mark.parametrize(
    "body",
    [
        '(answer "hello world")\n)',
        '(answer\n "hello world"\n)\n)',
        '(answer "hello world")\r\n\t)\r\n',
    ],
)
def test_one_call_clean_save_future_prompt_and_durable_raw_receipt(body):
    session, pipeline = setup()
    response = f"```sxpb > answer.sxpb\n{body}\n```"
    changed, calls = execute(pipeline, [response])
    assert changed == ["answer.sxpb"] and len(calls) == 1
    stored = session.artifacts["answer.sxpb"]
    value = sxpb.loads(stored, precise=True)
    assert isinstance(value, sxpb.Mesg)
    assert value["answer"] == "hello world"
    assert sxpb.dumps(value).strip() == stored
    revision = session.revisions_for("answer.sxpb")[-1]
    # The audit receipt retains the exact body, including its final EOL.
    assert revision.raw_content == body + "\n"
    assert revision.fixups == [
        {
            "kind": "remove_trailing_close_paren",
            "offset": body.rindex(")"),
            "removed": ")",
        }
    ]
    _, next_calls = execute(pipeline, [None])
    prompt = next(m["content"] for m in next_calls[0] if m["role"] == "user")
    blocks = [b for b in parse_code_blocks(prompt) if b.filepath == "answer.sxpb"]
    assert blocks and all(b.content == stored + "\n" for b in blocks)
    reloaded = PaludoroSession()
    reloaded.from_dict(json.loads(json.dumps(session.to_dict())))
    assert reloaded.revisions_for("answer.sxpb")[-1].to_dict() == revision.to_dict()
    reloaded.rollback_turn(1)
    assert "answer.sxpb" not in reloaded.artifacts


def test_partial_repair_retry_view_errors_and_no_overwrite_across_three_attempts():
    session, pipeline = setup(("answer.sxpb", "other.sxpb"))
    good = '(answer "hello world")\n)'
    first = f"Prose remains\n```sxpb > answer.sxpb\n{good}\n```\n```sxpb > other.sxpb\n(broken\n```"
    second = "```sxpb > answer.sxpb\n(answer overwrite)\n```\n```sxpb > other.sxpb\n(still-broken\n```"
    third = "```sxpb > other.sxpb\n(status ok)\n```"
    changed, calls = execute(pipeline, [first, second, third])
    assert changed == ["answer.sxpb", "other.sxpb"] and len(calls) == 3
    value = sxpb.loads(session.artifacts["answer.sxpb"])
    assert isinstance(value, dict)
    assert value["answer"] == "hello world"
    assert len(session.revisions_for("answer.sxpb")) == 1
    view = retry_blocks(calls[1])
    good_block = next(b for b in view if b["path"] == "answer.sxpb")
    bad_block = next(b for b in view if b["path"] == "other.sxpb")
    assert good_block["content"] == session.artifacts["answer.sxpb"]
    assert bad_block["content"] == "(broken\n"
    assert any("Prose remains" in b["content"] for b in view)
    assert "Error for: other.sxpb" in calls[1][-1]["content"]
    assert first.endswith("(broken\n```")  # Original response string was not rewritten.


def test_repair_noop_retains_hidden_audit_without_triggering_downstream_changes():
    session, pipeline = setup()
    canonical = sxpb.dumps(sxpb.loads('(answer "hello world")', precise=True)).strip()
    session.save_artifact("answer.sxpb", canonical)
    changed, _ = execute(
        pipeline, ['```sxpb > answer.sxpb\n(answer "hello world")\n)\n```']
    )
    assert not changed
    revisions = session.revisions_for("answer.sxpb")
    assert len(revisions) == 2 and not revisions[-1].visible
    assert revisions[-1].raw_content and revisions[-1].fixups
    reloaded = PaludoroSession()
    reloaded.from_dict(json.loads(json.dumps(session.to_dict())))
    assert reloaded.revisions_for("answer.sxpb")[-1].fixups == revisions[-1].fixups
    reloaded.rollback_turn(1)
    assert reloaded.artifacts["answer.sxpb"] == canonical
    assert len(reloaded.revisions_for("answer.sxpb")) == 1
    assert "raw_content" not in reloaded.revisions_for("answer.sxpb")[0].to_dict()


def test_retry_projection_preserves_duplicate_prose_readonly_forbidden_and_unmatched():
    body = '(answer "hello world")\n)'
    raw = (
        f"Prose repeats {body}\n\n```sxpb < answer.sxpb\n{body}\n```\n"
        f"```sxpb > forbidden.sxpb\n{body}\n```\n"
        f"```sxpb > answer.sxpb\n{body}\n```\n"
        f">answer.sxpb\n{body}\n\n"
        f"```sxpb > answer.sxpb\n{body}\n```\n"
        f"```sxpb > broken.sxpb\n(unfinished"
    )
    canonical = sxpb.dumps({"answer": "hello world"}).strip()
    projection = sxpb.loads(
        _retry_view(raw, {"answer.sxpb": canonical}).split("\n", 1)[1]
    )
    assert isinstance(projection, dict)
    view = projection["blocks"]
    writes = [b for b in view if b["path"] == "answer.sxpb" and b["operation"] == ">"]
    assert len(writes) == 2
    assert writes[0]["content"] == body + "\n" and writes[1]["content"] == canonical
    assert next(b for b in view if b["operation"] == "<")["content"] == body + "\n"
    assert (
        next(b for b in view if b["path"] == "forbidden.sxpb")["content"] == body + "\n"
    )
    assert any(
        ">answer.sxpb\n" in b["content"] for b in view if b["error"] == "not_fenced"
    )
    broken = next(b for b in view if b["path"] == "broken.sxpb")
    assert broken["error"] == "unmatched_fence" and broken["content"] == "(unfinished"


@pytest.mark.parametrize(
    "body", ["(answer bad))", "(answer bad)\n)\n)", '(answer "bad\n)']
)
def test_unrepairable_stays_rejected(body):
    session, pipeline = setup()
    changed, calls = execute(pipeline, [f"```sxpb > answer.sxpb\n{body}\n```"] * 3)
    assert not changed and len(calls) == 3
    assert "answer.sxpb" not in session.artifacts


def test_repaired_wrong_type_still_rejected_without_audit(tmp_path):
    default = tmp_path / "default.sxpb"
    default.write_text("(phase default)")
    session, pipeline = setup()
    pipeline.agent_dict["test"]["expose_by_artipath"] = [
        {"answer.sxpb": {"default": str(default), "required": True}}
    ]
    changed, calls = execute(
        pipeline, ["```sxpb > answer.sxpb\n(()) one two\n)\n```"] * 3
    )
    assert not changed and len(calls) == 3
    assert "answer.sxpb" not in session.artifacts
    assert "Wrong top-level" in calls[1][-1]["content"]


def test_precise_collection_kinds_and_plain_text_storage_policy():
    session, pipeline = setup(("answer.sxpb", "note.txt"))
    source = '(bag (()) one two)(variant ()(name "value"))(many (()) (x 1))'
    changed, _ = execute(
        pipeline,
        [
            f"```sxpb > answer.sxpb\n{source}\n)\n```\n```text > note.txt\nKeep ) literally\n```"
        ],
    )
    value = sxpb.loads(session.artifacts["answer.sxpb"], precise=True)
    assert isinstance(value, sxpb.Mesg)
    assert isinstance(value["bag"], sxpb.List) and isinstance(value["many"], sxpb.Many)
    assert sxpb.dumps(value) == sxpb.dumps(sxpb.loads(source, precise=True))
    # Storage trimming is an application policy, separate from block parsing.
    assert session.artifacts["note.txt"] == "Keep ) literally"
    assert changed == ["answer.sxpb", "note.txt"]

import json

import pytest

from paludoro.state import PaludoroSession
from test.parse_fixup_test import execute, setup


@pytest.mark.parametrize("repaired", [False, True])
@pytest.mark.parametrize("repeat_answer", [False, True])
def test_canonical_noop_is_accepted_and_protected_across_sibling_retry(
    repaired, repeat_answer
):
    session, pipeline = setup(("answer.sxpb", "other.sxpb"))
    session.save_artifact("answer.sxpb", "(answer same)")
    body = "(answer same)" + ("\n)" if repaired else "")
    first = f"```sxpb > answer.sxpb\n{body}\n```\n```sxpb > other.sxpb\n(broken\n```"
    second = "```sxpb > other.sxpb\n(status ok)\n```"
    if repeat_answer:
        second += "\n```sxpb > answer.sxpb\n(answer overwrite)\n```"
    changed, calls = execute(pipeline, [first, second, second])
    assert len(calls) == 2 and changed == ["other.sxpb"]
    assert session.artifacts["answer.sxpb"] == "(answer same)"
    assert "Accepted: answer.sxpb" in calls[1][-1]["content"]
    assert len(session.revisions_for("answer.sxpb")) == (2 if repaired else 1)


def audited_session():
    session = PaludoroSession()
    session.save_artifact("answer.sxpb", "(answer old)", turn=1)
    session.save_artifact("answer.sxpb", "(answer new)", turn=2)
    session.save_artifact(
        "answer.sxpb",
        "(answer new)",
        turn=3,
        raw_content="(answer new)\n)",
        fixups=[{"kind": "remove_trailing_close_paren", "offset": 13, "removed": ")"}],
    )
    return session


def reload(session):
    other = PaludoroSession()
    other.from_dict(json.loads(json.dumps(session.to_dict())))
    return other


@pytest.mark.parametrize("reload_first", [False, True])
def test_deleting_visible_revision_does_not_restore_audit_only_value(reload_first):
    session = audited_session()
    if reload_first:
        session = reload(session)
    session.delete_visible_version("answer.sxpb", 1)
    assert session.artifacts["answer.sxpb"] == "(answer old)"
    assert session.visible_versions("answer.sxpb") == [["(answer old)", 1]]
    records = session.revisions_for("answer.sxpb")
    assert len(records) == 2 and records[-1].fixups
    other = reload(session)
    assert other.artifacts["answer.sxpb"] == "(answer old)"
    assert [r.to_dict() for r in other.revisions_for("answer.sxpb")] == [
        r.to_dict() for r in records
    ]


def test_rollback_ignores_later_audit_but_keeps_real_hidden_writes():
    session = audited_session()
    session.rollback_turn(2)
    assert session.artifacts["answer.sxpb"] == "(answer old)"
    session.rollback_turn(1)
    assert "answer.sxpb" not in session.artifacts
    assert session.revisions_for("answer.sxpb")[-1].fixups
    assert "answer.sxpb" not in reload(session).artifacts
    # Hidden transcript/legacy writes are state, unlike repair-only receipts.
    session.save_artifact(
        "answer.sxpb", "(answer hidden)", turn=4, create_version=False
    )
    other = reload(session)
    assert other.artifacts["answer.sxpb"] == "(answer hidden)"
    other.rollback_turn(3)
    assert other.artifacts["answer.sxpb"] == "(answer hidden)"

from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
import pytest

import paludoro.server as server
from paludoro.state import PaludoroSession


@pytest.fixture
def reload_session(monkeypatch, tmp_path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("PALUDORO_CONFIG_DIR", str(config_dir))
    monkeypatch.setattr(server, "CHAT_HISTORY_ARTIFACT", "chat_history.sxpb")
    monkeypatch.setattr(server, "config", {"agent_dict": {"before": {}}})
    monkeypatch.setattr(server, "ARTIFACTS_FILE", tmp_path / "artifacts.json")
    session = PaludoroSession(default_artifacts={"look.sxpb": "(look old)"})
    session.reset()
    monkeypatch.setattr(server, "global_session", session)
    return session, config_dir


def test_reload_applies_file_edits_without_losing_the_session(reload_session):
    session, config_dir = reload_session
    turn = session.begin_chat_turn("Hello")
    session.save_artifact("note.txt", "keep my edit", source="manual")
    session.save_artifact("memory.txt", "generated", turn=turn.id)
    (config_dir / "config.sxpb").write_text(
        "(agent_dict (after ()))\n(expose_filepaths (()) look.sxpb note.txt)"
    )
    (config_dir / "look.sxpb").write_text("(look new)")
    (config_dir / "note.txt").write_text("new default")
    client = TestClient(server.app)

    response = client.post("/api/config/reload")

    assert response.status_code == 200, response.text
    assert client.get("/api/agents").json()["agents"] == ["after"]
    artifacts = client.get("/api/artifacts").json()["artifacts"]
    assert artifacts == {
        "look.sxpb": "(look new)",
        "note.txt": "keep my edit",
        "memory.txt": "generated",
    }
    stored = server.json.loads(server.ARTIFACTS_FILE.read_text())
    assert stored["artifacts"] == artifacts
    assert stored["chat_turns"] == [{"id": turn.id, "user_message": "Hello"}]
    assert client.post("/api/history", json={"history": []}).status_code == 200
    assert client.get("/api/artifacts").json()["artifacts"]["note.txt"] == "new default"


def test_invalid_default_does_not_partially_apply_new_config(reload_session):
    _, config_dir = reload_session
    (config_dir / "config.sxpb").write_text(
        "(agent_dict (after ()))\n(expose_filepaths (()) look.sxpb broken.sxpb)"
    )
    (config_dir / "look.sxpb").write_text("(look new)")
    (config_dir / "broken.sxpb").write_text("(incomplete")
    client = TestClient(server.app)

    response = client.post("/api/config/reload")

    assert response.status_code == 400
    assert "broken.sxpb" in response.json()["error"]
    assert client.get("/api/agents").json()["agents"] == ["before"]
    assert client.get("/api/artifacts").json()["artifacts"] == {
        "look.sxpb": "(look old)"
    }


@pytest.mark.asyncio
async def test_reload_refuses_an_admitted_manual_run_before_it_starts(
    reload_session, monkeypatch
):
    _, config_dir = reload_session
    (config_dir / "config.sxpb").write_text("(agent_dict (after ()))")

    async def run_agent(self, name):
        pass

    monkeypatch.setattr(server.AgentPipeline, "run_agent", run_agent)
    background = BackgroundTasks()
    await server.run_specific_agent("before", background)

    blocked = await server.reload_config()
    assert blocked.status_code == 409
    await background()
    assert await server.reload_config() == {"status": "ok"}

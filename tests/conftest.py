import pytest


@pytest.fixture(autouse=True)
def private_daemon_state(tmp_path_factory, monkeypatch):
    """Never reach or start the user's resident daemon from a test."""
    monkeypatch.setenv("SKILL_ROUTER_STATE", str(tmp_path_factory.mktemp("state")))
    # Hook subprocesses inherit this and never spawn a detached daemon.
    monkeypatch.setenv("SKILL_ROUTER_DAEMON", "off")
    started = []
    monkeypatch.setattr("skill_router.daemon.start", lambda warm=None: started.append(warm))
    return started

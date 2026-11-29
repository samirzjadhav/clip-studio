"""Every test starts clean: an empty pop-ups folder, and no memory of earlier Gemini calls, so nothing on this PC
(or left by another test) changes what a test sees."""
import pytest


@pytest.fixture(autouse=True)
def own_popups_folder(tmp_path_factory, monkeypatch):
    folder = tmp_path_factory.mktemp("popups")
    monkeypatch.setattr("clipstudio.popups.default_folder", lambda: str(folder))


@pytest.fixture(autouse=True)
def fresh_gemini_state(tmp_path_factory, monkeypatch):
    from clipstudio import aicaption
    path = str(tmp_path_factory.mktemp("gemini") / "gemini-state.json")
    monkeypatch.setattr(aicaption, "state_file", lambda: path)
    monkeypatch.setattr(aicaption, "_resting_until", 0.0)
    monkeypatch.setattr(aicaption, "_cooling", {})
    monkeypatch.setattr(aicaption, "_worked", {})
    monkeypatch.setattr(aicaption, "_order", {})


@pytest.fixture(autouse=True)
def own_data_folder(tmp_path_factory, monkeypatch):
    """No test may write into the real app data: a test's library is in a temp folder, but its transcripts and
    signals are found by session id, and session 1 is a real stream on a PC that also runs the app."""
    monkeypatch.setenv("CLIPSTUDIO_DATA", str(tmp_path_factory.mktemp("data")))

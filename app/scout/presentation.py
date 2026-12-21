"""Bounded, temporary, per-browser presentation state for the single-process local demo."""
from dataclasses import dataclass, field
from threading import RLock
from time import monotonic
from typing import Literal

from app.scout import challenges, decisions as ds
from app.scout.workflow import required

COOKIE = "scout_stage"
TTL = 900
lock = RLock()
sessions = {}


@dataclass
class Session:
    run: str
    expires: float
    version: int = 0
    history: list = field(default_factory=list)
    screen: dict | None = None
    review: dict | None = None


def identity(request):
    stage = request.cookies.get(COOKIE)
    required(stage, "Reload the desk to start a presentation session.")
    return request.cookies.get("scout_session"), stage


def get(request, state, create=False):
    with lock:
        now = monotonic()
        for k in list(sessions):
            if sessions[k].expires <= now:
                del sessions[k]
        if not request.cookies.get(COOKIE) and not create:
            return None
        key = identity(request)
        session = sessions.get(key)
        if session and session.run != state["run"]:
            del sessions[key]
            session = None
        if not session and create:
            required(len(sessions) < 128, "Too many active sessions.")
            session = sessions[key] = Session(state["run"], now + TTL)
        return session


def screen(request, state):
    with lock:
        session = get(request, state)
        if session and session.screen:
            if session.version != state["version"]:
                return dict(stale=True)
            return session.screen


class Command(ds.Strict):
    action: Literal["start", "follow", "undo", "clear", "recalculate"]
    version: int
    question: challenges.Question | None = None
    source: Literal["Manual", "Dot-guided"] = "Manual"


def run(request, state, command):
    with lock:
        session = get(request, state, True)
        action = command.action
        # A live update can arrive between the last poll and a click on Return to live.
        # Allow clearing that preview, but keep a newer preview from another tab intact.
        clearing_seen_preview = action == "clear" and command.version == session.version
        required(command.version == state["version"] or clearing_seen_preview,
                 "Live data changed. Refresh and recalculate.")
        history = session.history.copy()
        if action in ("follow", "undo"):
            required(history and session.version == state["version"], "Preview expired or stale. Recalculate first.")
        if action == "start":
            history = []
        if action in ("start", "follow"):
            required(command.question and len(history) < 20, "Start a new challenge.")
            history.append(command.question)
        elif action == "clear":
            history = []
        elif action == "undo":
            history.pop()
        else:
            required(history, "Start a new challenge.")
        result = None
        if history:
            args = ds.active(state), state["pool"]
            result = challenges.simulate(*args, history)
            result.update(source=command.source, depth=len(history), version=state["version"])
            if len(history) > 1 and "projected" in result:
                previous = challenges.simulate(*args, history[:-1])
                if "projected" in previous:
                    result["previous"] = previous["projected"]["coverage"]
                    result["previous_title"] = previous["title"]
        session.version = state["version"]
        session.history = history
        session.screen = result
        session.expires = monotonic() + TTL
        return result

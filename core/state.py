"""All ordinary job transitions. Recovery is a separate startup operation."""
from typing import Literal

Status = Literal["queued", "downloading", "verifying", "completed", "paused", "failed", "cancelled"]
Command = Literal["start", "pause", "resume", "cancel", "retry"]

_EDGES = {
    "queued": {"downloading"},
    "downloading": {"verifying", "paused", "failed", "cancelled"},
    "verifying": {"completed", "failed"},
    "paused": {"queued"},
    "failed": {"queued"},
}


def validate_transition(current: Status, target: Status, *, recovery: bool = False) -> None:
    if recovery and current in ("downloading", "verifying") and target == "queued":
        return
    if target not in _EDGES.get(current, ()):
        raise ValueError(f"Invalid download transition {current} -> {target}")


def command_target(current: Status, command: Command) -> Status:
    actions: dict[Command, tuple[Status, Status]] = {
        "start": ("queued", "queued"),  # Dispatch through the queue, never bypass caps.
        "pause": ("downloading", "paused"),
        "cancel": ("downloading", "cancelled"),
        "resume": ("paused", "queued"),
        "retry": ("failed", "queued"),
    }
    if command not in actions or current != actions[command][0]:
        raise ValueError(f"Cannot {command} a {current} download")
    return actions[command][1]

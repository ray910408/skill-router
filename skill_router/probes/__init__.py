"""Isolated agent capability probes. Import only the requested adapter."""

from importlib import import_module

AGENTS = ("codex", "claude", "cursor")
CHECKS = ("catalog", "submit", "additional_context", "manual", "selected_version", "cleanup")


def probe(agent: str) -> dict:
    if agent not in AGENTS:
        raise ValueError("unknown agent")
    try:
        result = import_module(f".{agent}", __name__).run()
        if any(
            key not in result["checks"]
            or result["checks"][key] is not None
            and type(result["checks"][key]) is not bool
            for key in CHECKS
        ):
            raise ValueError("invalid checks")
        return {"agent": agent, **result}
    except Exception as exc:
        # Host output and paths can contain personal information. Never echo them here.
        return {
            "agent": agent,
            "version": None,
            "error": type(exc).__name__,
            "checks": dict.fromkeys(CHECKS),
        }

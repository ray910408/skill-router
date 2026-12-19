"""The CLI writes machine-readable results to stdout."""

import argparse
import json

from .probes import AGENTS, probe


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="skill-router")
    commands = parser.add_subparsers(required=True, dest="command")
    diagnose = commands.add_parser("probe", help="check isolated host capabilities")
    diagnose.add_argument("--agent", choices=(*AGENTS, "all"), default="all")
    args = parser.parse_args(argv)
    reports = [probe(name) for name in AGENTS if args.agent in (name, "all")]
    print(json.dumps(reports, indent=2))
    return int(
        any(report.get("error") or report["checks"]["cleanup"] is False for report in reports)
    )

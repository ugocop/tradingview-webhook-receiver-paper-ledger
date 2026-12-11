"""CLI: python -m receiver replay | python -m receiver serve."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

import uvicorn

from receiver.api import create_app
from receiver.config import ConfigError, load_config
from receiver.replay import run_replay


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m receiver")
    sub = parser.add_subparsers(dest="command", required=True)

    replay_parser = sub.add_parser(
        "replay",
        help="Replay the sample webhook fixture into a fresh paper ledger",
    )
    replay_parser.add_argument("--fixture", default="data/sample_webhooks.jsonl")
    replay_parser.add_argument("--out", default="outputs")

    serve_parser = sub.add_parser(
        "serve",
        help="Serve POST /webhook and GET /health",
    )
    serve_parser.add_argument("--port", type=int, default=8000)

    args = parser.parse_args(argv)
    try:
        if args.command == "replay":
            summary = run_replay(args.fixture, args.out)
            print(json.dumps(summary, indent=2))
            return
        serve(args.port)
    except ConfigError as exc:
        print(f"Invalid config: {exc}", file=sys.stderr)
        sys.exit(1)


def serve(port: int) -> None:
    """Run uvicorn with a ledger at outputs/live_ledger.db (not part of the demo replay)."""
    config = load_config()
    live_db = str(Path(config.output_dir) / "live_ledger.db")
    config = replace(config, db_path=live_db)
    app = create_app(config)
    uvicorn.run(app, host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()

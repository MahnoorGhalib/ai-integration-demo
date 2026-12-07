"""Command line.

    helpdesk seed                  # (re)build the demo database: 30 customers, 80 orders, 60 tickets
    helpdesk serve                 # the web app on http://localhost:8000
    helpdesk tag --all             # AI-tag the tickets that have no AI tags yet
    helpdesk digest [--day DATE]   # today's digest as e-mail-ready text
    helpdesk usage                 # AI calls, tokens, cost and errors per feature
    helpdesk features              # which AI features are on

Exit codes: 0 ok, 1 the AI feature is switched off or unavailable, 2 bad input.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .ai import AIService
from .config import Settings
from .db import Database
from .seed import seed


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="helpdesk", description="Nordwind Outdoor helpdesk with optional AI.")
    parser.add_argument("--db", help="SQLite database (default: DB_PATH or data/helpdesk.db)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("seed", help="rebuild the demo database")
    serve = sub.add_parser("serve", help="run the web app")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    tag = sub.add_parser("tag", help="AI-tag tickets")
    tag.add_argument("--all", action="store_true", help="every ticket without AI tags")
    tag.add_argument("ticket", nargs="?", type=int)
    digest = sub.add_parser("digest", help="print the daily digest")
    digest.add_argument("--day", help="YYYY-MM-DD (default: the latest day with tickets)")
    sub.add_parser("usage", help="AI usage, cost and errors per feature")
    sub.add_parser("features", help="show which AI features are on")
    args = parser.parse_args(argv)

    settings = Settings()
    if args.db:
        settings.db_path = args.db

    if args.command == "seed":
        seed(settings.db_path)
        print(f"Demo data written to {settings.db_path}")
        return 0
    if args.command == "serve":
        import uvicorn

        from .web import create_app

        uvicorn.run(create_app(settings), host=args.host, port=args.port)
        return 0

    if not Path(settings.db_path).exists():
        seed(settings.db_path)
    try:
        ai = AIService(settings, Database(settings.db_path))
        if args.command == "features":
            for name, on in ai.features().items():
                print(f"{name:8} {'on' if on else 'off'}")
            print(f"\nprovider: {settings.provider} ({settings.model_name}), masking: "
                  f"{'on' if settings.mask_personal_data else 'off'}")
            return 0
        if args.command == "usage":
            print(json.dumps(ai.usage_report(), indent=2, default=str))
            return 0
        if args.command == "tag":
            if not ai.enabled("autotag"):
                print("Auto-tagging is switched off (AI_ENABLED / AI_AUTOTAG).", file=sys.stderr)
                return 1
            if args.all:
                print(f"Tagged {ai.backfill_tags(limit=10_000)} tickets.")
                return 0
            if args.ticket is None:
                print("Give a ticket number or --all.", file=sys.stderr)
                return 2
            tags = ai.tag_ticket(args.ticket, force=True)
            print(json.dumps(tags, indent=2) if tags else "AI unavailable: the ticket stays untagged.")
            return 0 if tags else 1
        if args.command == "digest":
            result = ai.digest(args.day)
            if result is None:
                print("The daily digest is switched off (AI_ENABLED / AI_DIGEST).", file=sys.stderr)
                return 1
            print(result["text"])
            if result["source"] == "fallback":
                print("\n(plain fallback: the AI was unavailable)", file=sys.stderr)
            return 0
    except LookupError as err:
        print(err, file=sys.stderr)
        return 2
    except ValueError as err:  # unknown provider and similar configuration errors
        print(err, file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

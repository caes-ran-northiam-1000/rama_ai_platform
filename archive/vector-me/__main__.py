"""Run the vector store GUI or its display-free service tests."""
from __future__ import annotations

import argparse
import json
import sys

if "--self-test" in sys.argv:
    from vector_me.core import run_self_tests
    raise SystemExit(run_self_tests())

cli_flags = {"--help", "--status", "--activate", "--stale", "--data-root"}
if any(arg in cli_flags for arg in sys.argv[1:]):
    from vector_me.core import DEFAULT_DATA_ROOT, VectorStoreService

    parser = argparse.ArgumentParser(description="Inspect local Rama vector stores.")
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--status", action="store_true", help="Print local store status as JSON.")
    actions.add_argument("--activate", metavar="NAME", help="Activate a complete local store.")
    actions.add_argument("--stale", action="store_true", help="Print stale chunk counts as JSON.")
    parser.add_argument("--data-root", default=str(DEFAULT_DATA_ROOT))
    args = parser.parse_args()
    service = VectorStoreService(args.data_root)
    try:
        if args.status:
            result = service.load_status()
        elif args.stale:
            result = service.stale_counts()
        else:
            service.activate_local(args.activate)
            result = {"active_model": service.active_model(), "status": "complete"}
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0)

from vector_me.app import main
raise SystemExit(main())

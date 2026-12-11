"""Command line: python -m rama_server {serve,vision-serve,create-admin,check}."""
from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import sys


def _serve(args) -> int:
    import uvicorn

    from .app import create_app
    from .settings import load_settings
    s = load_settings(args.config, args.root)
    if args.host:
        s.host = args.host
    if args.port:
        s.port = args.port
    if s.host not in {"127.0.0.1", "localhost", "::1"} and not (s.is_https or s.trusted_proxies):
        logging.warning("Binding to %s without TLS or a trusted reverse proxy: passwords and session cookies "
                        "will cross the network in clear text. Configure server.tls_certfile/keyfile or run behind "
                        "Caddy (deploy/Caddyfile).", s.host)
    if "*" in s.allowed_hosts:
        logging.warning("allowed_hosts contains '*': Host header validation is disabled.")
    uvicorn.run(create_app(s), host=s.host, port=s.port, ssl_certfile=s.tls_certfile, ssl_keyfile=s.tls_keyfile,
                proxy_headers=False, server_header=False, log_level=args.log_level, timeout_graceful_shutdown=10)
    return 0


def _vision_serve(args) -> int:
    from .llm.vision_server import vision_server_command
    from .settings import load_settings

    settings = load_settings(args.config, args.root)
    if not settings.vision_enabled:
        print("Vision is disabled in the active configuration.", file=sys.stderr)
        return 2
    try:
        command = vision_server_command(settings)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    os.execv(command[0], command)
    return 0


def _create_admin(args) -> int:
    from .legacy.accounts import AccountStore
    from .settings import load_settings
    s = load_settings(args.config, args.root)
    store = AccountStore(s.users_root)
    with store._connect() as c:
        if c.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
            print("Users already exist; the first registered account is the administrator.", file=sys.stderr)
            return 1
    pw = args.password or getpass.getpass("Password: ")
    user, _token, _csrf = store.register(first_name=args.first_name, last_name=args.last_name, username=args.username,
                                         email=args.email, phone="", password=pw, confirm_password=pw)
    with store._connect() as c:
        c.execute("UPDATE users SET email_verification_required=0 WHERE user_id=?", (user["user_id"],))
        c.commit()
    print(json.dumps({"created": user["username"], "is_admin": True}))
    return 0


def _check(args) -> int:
    import asyncio

    from .llm.manager import ModelManager
    from .rag.parsers import SUPPORTED_EXTENSIONS
    from .settings import load_settings
    s = load_settings(args.config, args.root)
    report = {"python": sys.version.split()[0], "data_root": str(s.data_root), "users_root": str(s.users_root),
              "feedback": str(s.feedback_path), "https": s.is_https, "allowed_hosts": s.allowed_hosts,
              "formats": SUPPORTED_EXTENSIONS}
    mgr = ModelManager(s.project_root, s.allowed_model_hosts)

    async def probe() -> dict:
        await mgr.activate_from_config(s.section("model"))
        try:
            return await mgr.backend.health()
        except Exception as exc:  # health() is best-effort
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            await mgr.backend.close()

    report["model_health"] = asyncio.run(probe())
    report["model"] = mgr.status()
    print(json.dumps(report, indent=2, default=str))
    return 0 if not mgr.last_error and report["model_health"].get("ok", True) else 2


def _import_corpus(args) -> int:
    """Explicitly import the configured legacy corpus into the active index."""
    import asyncio

    from .app import create_app
    from .rag.ingest import import_legacy_corpus
    from .settings import load_settings

    s = load_settings(args.config, args.root)
    if not s.knowledge_paths:
        print("No knowledge paths configured.")
        return 0
    app = create_app(s, load_model=False, import_corpus=False)

    async def run() -> dict:
        async with app.router.lifespan_context(app):
            return await import_legacy_corpus(
                app.state.index, app.state.models,
                app.state.pipeline._embedding_model_name, s.knowledge_paths)

    report = asyncio.run(run())
    print(json.dumps(report, indent=2, default=str))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="rama-server")
    ap.add_argument("--config", help="path to config.json (default: ./config.json or $RAMA_CONFIG)")
    ap.add_argument("--root", help="project root (default: cwd or $RAMA_PROJECT_ROOT)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("serve")
    sp.add_argument("--host")
    sp.add_argument("--port", type=int)
    sp.add_argument("--log-level", default="info")
    sub.add_parser("vision-serve", help="run the configured local vision model server")
    ca = sub.add_parser("create-admin")
    ca.add_argument("--username", required=True)
    ca.add_argument("--email", required=True)
    ca.add_argument("--first-name", default="Admin")
    ca.add_argument("--last-name", default="User")
    ca.add_argument("--password")
    sub.add_parser("check")
    sub.add_parser("import-corpus", help="explicitly import configured legacy knowledge files")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return {"serve": _serve, "vision-serve": _vision_serve, "create-admin": _create_admin, "check": _check,
            "import-corpus": _import_corpus}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())

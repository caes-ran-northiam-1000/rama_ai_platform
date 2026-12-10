"""Rama Coffee Shop — entry point -> modular rcs_app package."""
from __future__ import annotations
from pathlib import Path


def main() -> int:
    from .rcs_app.__main__ import main as app_main
    return app_main()



# ============================================================ F1: headless CLI ====
def _cli() -> int:
    """`python -m rama_coffee_shop.rcs <cmd>` — headless core access."""
    import argparse, os, sys, json
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    ap = argparse.ArgumentParser(prog="rcs")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_ask = sub.add_parser("ask"); p_ask.add_argument("question"); p_ask.add_argument("--model", default=""); p_ask.add_argument("--kb", nargs="*", default=[])
    p_kb = sub.add_parser("kb"); p_kb.add_argument("action", choices=["list", "search", "add"]); p_kb.add_argument("arg", nargs="?"); p_kb.add_argument("--kb", nargs="*", default=[])
    p_exp = sub.add_parser("export"); p_exp.add_argument("chat_id")
    p_eval = sub.add_parser("eval"); p_eval.add_argument("cases_jsonl"); p_eval.add_argument("--kb", nargs="*", default=[])
    p_srv = sub.add_parser("serve"); p_srv.add_argument("--port", type=int, default=8768)
    p_srv.add_argument("--token", default="")
    p_srv.add_argument("--model", default="")
    sub.add_parser("doctor")
    args = ap.parse_args()

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from rcs_app import _core as core

    def _kb(extra=()):
        kb = core.Knowledge()
        # default corpus if present and no explicit paths
        paths = list(extra) or [str(core.ROOT / "rama_data_room" / "knowledge_source" / "default")]
        for pth in paths:
            p = Path(pth)
            if p.is_dir():
                for f in sorted(p.glob("*.jsonl")) + sorted(p.glob("*.txt")) + sorted(p.glob("*.md")):
                    try: kb.add(f)
                    except Exception: pass
            elif p.exists():
                try: kb.add(p)
                except Exception: pass
        return kb

    if args.cmd == "kb":
        kb = _kb(getattr(args, "kb", []))
        if args.action == "list":
            for p_, ch in kb.docs.items(): print(f"{p_}  ({len(ch)} chunks)")
        elif args.action == "search" and args.arg:
            for r in kb.search(args.arg, 5): print(f"[{r['score']}] {r['source']}: {r['text'][:120]}")
        elif args.action == "add" and args.arg:
            print(f"added {kb.add(Path(args.arg))} chunks")
        return 0
    if args.cmd == "export":
        try:
            print(json.dumps(core.Store.export(args.chat_id), ensure_ascii=False, indent=2))
        except KeyError as exc:
            print(f"error: {exc}", file=sys.stderr); return 1
        return 0
    if args.cmd == "eval":
        cases = core.load_eval_cases(args.cases_jsonl)
        rep = core.eval_retrieval(_kb(getattr(args, "kb", [])), cases)
        print(json.dumps({k: v for k, v in rep.items() if k != "details"}, indent=2))
        for d in rep["details"]:
            print(("HIT " if d["hit"] else "MISS") + f"  {d['query'][:60]}")
        return 0 if rep["hit_rate"] >= 0.5 else 1
    if args.cmd == "doctor":
        ok = True
        def check(name, fn):
            nonlocal ok
            try:
                detail = fn()
                print(f"  ok    {name}: {detail}")
            except Exception as exc:
                ok = False
                print(f"  FAIL  {name}: {exc}")
        print("rcs doctor")
        check("python", lambda: sys.version.split()[0])
        check("PySide6", lambda: __import__("PySide6").__version__)
        check("rama_shell_v5", lambda: __import__("rama_shell_v5").__file__)
        check("rama_slm", lambda: __import__("rama_slm").__file__)
        check("data dir", lambda: str(core.DATA))
        check("chats dir", lambda: (core.CHATS.mkdir(parents=True, exist_ok=True) or str(core.CHATS)))
        check("kb index", lambda: f"{len(core.Knowledge().docs)} docs")
        try:
            from rama_slm import runtime_daemon
            check("daemon", lambda: "running" if runtime_daemon.is_running() else "not running")
        except Exception as exc:
            print(f"  info  daemon: {exc}")
        check("cryptography", lambda: __import__("cryptography").__version__)
        return 0 if ok else 1
    if args.cmd == "serve":
        eng = core.Engine()
        if args.model:
            from rcs_app._pages import LoadRequest
            (eng.host or eng.backend).load(LoadRequest(source=args.model, engine="llama_cpp",
                                         context_length=24576, adapter=None,
                                         revision=None, trust_remote_code=False))
            eng.loaded, eng.source = True, args.model
        core.serve_local_api(eng, core.Knowledge(), port=args.port, token=args.token)
        return 0
    if args.cmd == "ask":
        eng = core.Engine()
        if args.model:
            from rcs_app._pages import LoadRequest
            (eng.host or eng.backend).load(LoadRequest(source=args.model, engine="llama_cpp",
                                         context_length=24576, adapter=None,
                                         revision=None, trust_remote_code=False))
            eng.loaded, eng.source = True, args.model
        if not eng.ready:
            print("no model loaded — pass --model", file=sys.stderr); return 1
        srcs = _kb(getattr(args, "kb", [])).search(args.question, 4)
        prompt = core.build_prompt_full(args.question, srcs)
        for item in eng.stream(prompt, srcs):
            if isinstance(item, str):
                print(item, end="", flush=True)
        print()
        return 0
    return 1


if __name__ == "__main__":
    import sys as _sys
    if len(_sys.argv) > 1 and _sys.argv[1] in ("ask", "kb", "export", "serve", "eval", "doctor"):
        raise SystemExit(_cli())
    raise SystemExit(main())

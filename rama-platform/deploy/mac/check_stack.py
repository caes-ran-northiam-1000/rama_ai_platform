"""Smoke-test the local llama-server pair used by Rama. Standard library only.

Usage: python rama-platform/deploy/mac/check_stack.py
Exits 0 when chat, embeddings, and a short generation all succeed.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

PROFILE = Path(__file__).resolve().parents[1] / "config.mac.json"
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def _origin(base_url: str) -> str:
    parsed = urlsplit(base_url)
    if parsed.scheme != "http" or parsed.hostname not in _LOOPBACK:
        raise ValueError(f"expected a loopback HTTP endpoint, got {base_url!r}")
    if parsed.username or parsed.password:
        raise ValueError("credentials are not allowed in local model URLs")
    return f"http://{parsed.netloc}"


def _profile() -> tuple[str, str, str, str]:
    path = Path(os.environ.get("RAMA_CONFIG") or PROFILE).expanduser()
    cfg = json.loads(path.read_text(encoding="utf-8"))
    chat_origin = _origin(str(cfg["model"]["base_url"]))
    embedding = cfg["embedding"]["config"]
    embed_origin = _origin(str(embedding["base_url"]))
    return (chat_origin, str(cfg["model"]["model"]),
            embed_origin, str(embedding["embedding_model"]))


def _post(url: str, body: dict, timeout: float = 120) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - loopback only
        return json.loads(resp.read())


def main() -> int:
    try:
        chat_origin, chat_model, embed_origin, embed_model = _profile()
        expected_dims = int(os.environ.get("RAMA_EXPECT_EMBED_DIM", "640"))
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        print(f"FAIL  profile           {exc}", file=sys.stderr)
        return 1

    checks = []
    for name, base in (("chat health", chat_origin), ("embedding health", embed_origin)):
        try:
            with urllib.request.urlopen(base + "/health", timeout=5):  # noqa: S310
                checks.append((name, True, "ok"))
        except (urllib.error.URLError, OSError) as exc:
            checks.append((name, False, str(exc)))
    try:
        vec = _post(embed_origin + "/v1/embeddings",
                    {"model": embed_model, "input": ["beacon"]})
        dims = len(vec["data"][0]["embedding"])
        checks.append(("embeddings", dims == expected_dims,
                       f"{dims} dimensions (expected {expected_dims})"))
    except Exception as exc:  # noqa: BLE001 - report any failure as a check result
        checks.append(("embeddings", False, str(exc)))
    try:
        out = _post(chat_origin + "/v1/chat/completions", {
            "model": chat_model,
            "messages": [{"role": "user", "content": "Reply with one word: hello"}],
            "max_tokens": 8, "temperature": 0,
        })
        text = out["choices"][0]["message"]["content"]
        checks.append(("generation", bool(text.strip()), repr(text.strip()[:40])))
    except Exception as exc:  # noqa: BLE001
        checks.append(("generation", False, str(exc)))

    ok = all(passed for _, passed, _ in checks)
    for name, passed, detail in checks:
        print(f"{'PASS' if passed else 'FAIL'}  {name:<17} {detail}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

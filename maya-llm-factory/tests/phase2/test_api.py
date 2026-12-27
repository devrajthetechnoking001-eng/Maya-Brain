#!/usr/bin/env python3
"""Automated API tests for Maya LLM Factory (operator-run against running services).

No servers are started by this test. It only sends HTTP requests.

Examples:
  python3 tests/phase2/test_api.py --base-url http://127.0.0.1:8001 --api-key $MAYA_CODER_API_KEY --model maya-coder
  python3 tests/phase2/test_api.py --base-url http://127.0.0.1:8002 --api-key $MAYA_GENERAL_API_KEY --model maya-general --include-multilingual
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request


def req(method: str, url: str, api_key: str | None = None, payload: dict | None = None, timeout: int = 120):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    if payload is not None:
        r.add_header("Content-Type", "application/json")
    if api_key:
        r.add_header("Authorization", f"Bearer {api_key}")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:  # noqa: S310
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, body
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        return e.code, body


def req_stream(url: str, api_key: str, payload: dict, timeout: int = 120):
    data = json.dumps(payload).encode("utf-8")
    r = urllib.request.Request(url, data=data, method="POST")
    r.add_header("Content-Type", "application/json")
    r.add_header("Authorization", f"Bearer {api_key}")
    r.add_header("Accept", "text/event-stream")
    with urllib.request.urlopen(r, timeout=timeout) as resp:  # noqa: S310
        chunks = []
        for raw in resp:
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                chunks.append(line)
            if line == "data: [DONE]":
                break
            if len(chunks) > 200:
                break
        return resp.status, chunks


def ok(name: str, cond: bool, detail: str = ""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f" :: {detail}" if detail else ""))
    return 0 if cond else 1


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--base-url", required=True)
    p.add_argument("--api-key", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--include-multilingual", action="store_true")
    args = p.parse_args()
    base = args.base_url.rstrip("/")
    failures = 0

    # health (no auth)
    status, body = req("GET", base + "/health")
    failures += ok("GET /health returns 200", status == 200, f"status={status}")

    # unauthenticated protected endpoint
    status, body = req("GET", base + "/v1/models")
    failures += ok("GET /v1/models without auth returns 401/503", status in (401, 503), f"status={status}")

    # wrong key
    status, body = req("GET", base + "/v1/models", api_key="wrong-key")
    failures += ok("GET /v1/models with wrong key returns 401", status == 401, f"status={status}")

    # models
    status, body = req("GET", base + "/v1/models", api_key=args.api_key)
    failures += ok("GET /v1/models returns 200", status == 200, f"status={status}")
    try:
        models = json.loads(body)
        ids = [m.get("id") for m in models.get("data", [])]
        failures += ok("model id present", args.model in ids, f"ids={ids}")
    except Exception as e:
        failures += ok("models response is JSON", False, str(e))

    # invalid request (missing messages)
    status, body = req("POST", base + "/v1/chat/completions", api_key=args.api_key, payload={"model": args.model})
    failures += ok("invalid chat request returns 400", status == 400, f"status={status}")

    # normal completion
    prompt = "Reply with exactly: MAYA_OK"
    status, body = req("POST", base + "/v1/chat/completions", api_key=args.api_key, payload={
        "model": args.model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 32,
        "temperature": 0.1,
        "stream": False,
    }, timeout=300)
    failures += ok("chat completion returns 200", status == 200, f"status={status}")
    if status == 200:
        try:
            data = json.loads(body)
            content = data["choices"][0]["message"]["content"]
            failures += ok("chat completion has content", isinstance(content, str) and len(content.strip()) > 0, f"content={content[:80]!r}")
        except Exception as e:
            failures += ok("chat completion JSON shape", False, str(e))

    # streaming
    try:
        status, chunks = req_stream(base + "/v1/chat/completions", api_key=args.api_key, payload={
            "model": args.model,
            "messages": [{"role": "user", "content": "Say hello in one short sentence."}],
            "max_tokens": 32,
            "temperature": 0.1,
            "stream": True,
        }, timeout=300)
        failures += ok("streaming returns 200", status == 200, f"status={status}")
        failures += ok("streaming has data chunks", len(chunks) > 0, f"chunks={len(chunks)}")
        failures += ok("streaming ends with DONE", any(c == "data: [DONE]" for c in chunks), f"last={chunks[-1] if chunks else None!r}")
    except Exception as e:
        failures += ok("streaming request", False, str(e))

    # multilingual / capability cases
    if args.include_multilingual:
        cases = [
            ("Bengali response", "বাংলায় এক বাক্যে বলো তুমি কেমন আছো?"),
            ("Hindi response", "हिंदी में एक वाक्य में जवाब दो: तुम क्या कर सकते हो?"),
            ("English response", "Answer in one short English sentence: what can you do?"),
            ("Coding ability", "Write a Python function named add(a,b) that returns the sum."),
        ]
        for name, prompt_text in cases:
            status, body = req("POST", base + "/v1/chat/completions", api_key=args.api_key, payload={
                "model": args.model,
                "messages": [{"role": "user", "content": prompt_text}],
                "max_tokens": 128,
                "temperature": 0.2,
                "stream": False,
            }, timeout=300)
            failures += ok(name + " returns 200", status == 200, f"status={status}")
            if status == 200:
                try:
                    data = json.loads(body)
                    content = data["choices"][0]["message"]["content"]
                    failures += ok(name + " has content", isinstance(content, str) and len(content.strip()) > 0, f"content={content[:120]!r}")
                except Exception as e:
                    failures += ok(name + " JSON shape", False, str(e))

    # status endpoint (auth)
    status, body = req("GET", base + "/v1/status", api_key=args.api_key)
    failures += ok("GET /v1/status returns 200", status == 200, f"status={status}")

    print(f"\nRESULT: {'PASS' if failures == 0 else 'FAIL'} ({failures} failures)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

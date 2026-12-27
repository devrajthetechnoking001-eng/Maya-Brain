#!/usr/bin/env python3
"""Benchmark an OpenAI-compatible Maya API endpoint.

Does NOT start servers. Run against an already-running service.

Example:
  python3 scripts/bench/benchmark_api.py \
    --base-url http://127.0.0.1:8001 \
    --api-key $MAYA_CODER_API_KEY \
    --model maya-coder \
    --prompt "Write a Python function to reverse a string."
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request


def post_json(url: str, api_key: str, payload: dict, timeout: int = 300):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {api_key}")
    start = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        body = resp.read().decode("utf-8")
    elapsed = time.time() - start
    return json.loads(body), elapsed


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--base-url", required=True)
    p.add_argument("--api-key", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--prompt", required=True)
    p.add_argument("--max-tokens", type=int, default=256)
    p.add_argument("--runs", type=int, default=3)
    args = p.parse_args()

    url = args.base_url.rstrip("/") + "/v1/chat/completions"
    results = []
    for i in range(args.runs):
        payload = {
            "model": args.model,
            "messages": [{"role": "user", "content": args.prompt}],
            "max_tokens": args.max_tokens,
            "temperature": 0.2,
            "stream": False,
        }
        body, elapsed = post_json(url, args.api_key, payload)
        usage = body.get("usage", {})
        completion_tokens = usage.get("completion_tokens")
        prompt_tokens = usage.get("prompt_tokens")
        tps = (completion_tokens / elapsed) if completion_tokens and elapsed > 0 else None
        results.append({
            "run": i + 1,
            "elapsed_s": round(elapsed, 3),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "tokens_per_second": round(tps, 3) if tps else None,
        })
        print(json.dumps(results[-1], ensure_ascii=False))

    if results:
        avg = sum(r["elapsed_s"] for r in results) / len(results)
        tps_vals = [r["tokens_per_second"] for r in results if r["tokens_per_second"]]
        print(json.dumps({
            "avg_elapsed_s": round(avg, 3),
            "avg_tokens_per_second": round(sum(tps_vals)/len(tps_vals), 3) if tps_vals else None,
            "runs": len(results),
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

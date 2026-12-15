"""One-off read-only probe: does the forecast Facebook post still exist?

Reads the post id from the state file (never prints ids or tokens) and
queries Graph API object + recent page posts. Temporary diagnostic.
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.parse
import urllib.request

API_BASE = "https://graph.facebook.com/"


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310 - fixed Graph API host
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True)
    parser.add_argument("--key", default="facebook:forecast_post:2026-12-16")
    args = parser.parse_args()

    page_id = os.environ.get("FACEBOOK_PAGE_ID", "")
    token = os.environ.get("FACEBOOK_PAGE_ACCESS_TOKEN", "")
    version = (os.environ.get("FACEBOOK_GRAPH_API_VERSION") or "v19.0").strip("/")
    if not page_id or not token:
        print("probe: FB env not configured")
        return 2

    state = json.loads(open(args.state, encoding="utf-8").read())
    record = next(
        (m for m in state.get("materials", []) if m.get("material_key") == args.key), None
    )
    if record is None:
        print("probe: record not found in state")
        return 1
    post_id = str(record.get("remote_id") or "")
    print(
        "probe: state record",
        "op_state=", record.get("op_state"),
        "has_post_id=", bool(post_id),
        "last_edited=", record.get("last_edited_at"),
    )
    if not post_id:
        return 1

    base = f"{API_BASE}{version}/"
    qs = urllib.parse.urlencode(
        {
            "fields": "id,created_time,is_published,is_hidden,privacy,message",
            "access_token": token,
        }
    )
    try:
        obj = _get(base + post_id + "?" + qs)
    except Exception as exc:  # urllib HTTPError carries the Graph error body
        body = getattr(exc, "read", lambda: b"")() or b""
        try:
            err = json.loads(body.decode("utf-8")).get("error", {})
        except Exception:
            err = {}
        print(
            "probe: object query FAILED",
            "http=", getattr(exc, "code", None),
            "error_code=", err.get("code"),
            "error_subcode=", err.get("error_subcode"),
            "error_type=", err.get("type"),
        )
        return 1
    print(
        "probe: object exists",
        "created_time=", obj.get("created_time"),
        "is_published=", obj.get("is_published"),
        "is_hidden=", obj.get("is_hidden"),
        "privacy=", obj.get("privacy"),
    )
    print("probe: message head:", str(obj.get("message", ""))[:120].replace("\n", " | "))

    feed_qs = urllib.parse.urlencode(
        {"fields": "id,created_time,message", "limit": 10, "access_token": token}
    )
    try:
        feed = _get(base + page_id + "/posts?" + feed_qs)
    except Exception as exc:
        print("probe: page posts query FAILED", getattr(exc, "code", None))
        return 1
    posts = feed.get("data", [])
    print("probe: page /posts returned", len(posts), "items in last 10")
    print("probe: forecast post present in /posts:", any(p.get("id") == post_id for p in posts))
    for p in posts:
        head = str(p.get("message", ""))[:60].replace("\n", " | ")
        print("probe: recent post", p.get("created_time"), "forecast=", p.get("id") == post_id, "|", head)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

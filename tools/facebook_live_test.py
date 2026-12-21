"""Live Facebook smoke test (manual dispatch only): create -> edit -> delete.

Builds real desireds from live parser data, publishes the first text
post and the first carousel post it finds, edits each message, then
deletes both posts and their uploaded photos. Credentials come from
the FACEBOOK_PAGE_ID / FACEBOOK_PAGE_ACCESS_TOKEN environment (GitHub
Secrets in Actions); values are never printed.
"""

from __future__ import annotations

import contextlib
import os
import sys

import requests

from publisher.facebook_client import DEFAULT_API_VERSION, RealFacebookClient
from publisher.facebook_materials import DesiredFacebook, build_facebook_desireds
from publisher.model import parse_address_slice, parse_gpv_slice, parse_profile
from publisher.source import RawFetcher, SourceClient
from publisher.timectx import RunContext

DATA_BASE_URL = "https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/data/"
MAIN_BASE_URL = "https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/main/"


def _exercise(
    client: RealFacebookClient,
    desired: DesiredFacebook,
    page_id: str,
    token: str,
) -> None:
    photo_ids = [client.upload_unpublished_photo(img) for img in desired.images]
    post_id = client.create_post(desired.message, photo_ids)
    print(f"created {desired.material_key} post_id={post_id}")
    client.edit_post(post_id, desired.message + "\n\n[Тест редагування — видаляється автоматично]")
    print(f"edited ok {post_id}")
    client.delete_post(post_id)
    print(f"deleted {post_id}")
    verify = requests.get(
        f"https://graph.facebook.com/v19.0/{post_id}",
        params={"access_token": token, "fields": "id"},
        timeout=30,
    )
    body = verify.json()
    error = body.get("error") if isinstance(body, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    print(f"post-delete check: http={verify.status_code} error_code={code}")
    if code != 100:
        print(f"WARNING: post {post_id} may still exist")
    for photo_id in photo_ids:
        with contextlib.suppress(Exception):
            client.delete_post(photo_id)
    print(f"cleanup done {desired.material_key} (page {page_id[-3:]})")


def main() -> int:
    page_id = os.environ.get("FACEBOOK_PAGE_ID", "")
    token = os.environ.get("FACEBOOK_PAGE_ACCESS_TOKEN", "")
    if not page_id or not token:
        print("FACEBOOK_PAGE_ID / FACEBOOK_PAGE_ACCESS_TOKEN not configured", file=sys.stderr)
        return 2
    ctx = RunContext.fix()
    source = SourceClient(RawFetcher(DATA_BASE_URL), RawFetcher(MAIN_BASE_URL))
    snapshot = source.collect(ctx)
    address_slices = {}
    gpv_slices = {}
    for key, item in snapshot.datasets.items():
        if not (item.integrity_ok and item.payload is not None):
            continue
        if key.startswith("gpv/"):
            gpv_slices[key] = parse_gpv_slice(key, item.payload)
        elif item.usable:
            address_slices[key] = parse_address_slice(key, item.payload)
    profile = parse_profile(snapshot.profile) if snapshot.profile is not None else None
    print("gpv/today status:", snapshot.datasets["gpv/today"].status)
    desireds, frozen = build_facebook_desireds(
        snapshot=snapshot,
        address_slices=address_slices,
        gpv_slices=gpv_slices,
        profile=profile,
        ctx=ctx,
        existing_records={},
    )
    print("desired:", [(d.material_key, len(d.images)) for d in desireds])
    print("frozen:", frozen)
    client = RealFacebookClient(
        page_id,
        token,
        api_version=os.environ.get("FACEBOOK_GRAPH_API_VERSION") or DEFAULT_API_VERSION,
    )
    exercised = 0
    seen_roles: set[str] = set()
    for desired in desireds:
        if desired.role in seen_roles:
            continue
        seen_roles.add(desired.role)
        _exercise(client, desired, page_id, token)
        exercised += 1
    print(f"LIVE TEST OK ({exercised} posts created/edited/deleted)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

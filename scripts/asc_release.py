#!/usr/bin/env python3
"""App Store Connect REST API v1 helper for automated TestFlight releases.

Requires:
  python3 -m pip install PyJWT cryptography
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import http.client
import json
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import jwt

ASC_BASE = "https://api.appstoreconnect.apple.com/v1"

TRANSIENT_HTTP_STATUSES = {429, 500, 502, 503, 504}
TRANSIENT_NET_ERRORS = (
    urllib.error.URLError,
    ssl.SSLError,
    TimeoutError,
    http.client.HTTPException,
    ConnectionError,
)
DIST_CERT_TYPES = {"DISTRIBUTION", "IOS_DISTRIBUTION"}


def make_asc_jwt(key_id: str, issuer_id: str, p8_path: Path) -> str:
    now = int(time.time())
    private_key = p8_path.read_text(encoding="utf-8")
    payload = {
        "iss": issuer_id,
        "iat": now - 30,
        "exp": now + 15 * 60,
        "aud": "appstoreconnect-v1",
    }
    token = jwt.encode(
        payload,
        private_key,
        algorithm="ES256",
        headers={"kid": key_id, "typ": "JWT"},
    )
    return token if isinstance(token, str) else token.decode("utf-8")


def asc_request_raw(
    method: str,
    path: str,
    token: str,
    body: dict | None = None,
    allowed_statuses: tuple[int, ...] = (),
    max_attempts: int = 4,
) -> tuple[int, dict]:
    url = path if path.startswith("http") else f"{ASC_BASE}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"

    is_get = method.upper() == "GET"
    attempts = max(1, max_attempts) if is_get else min(2, max(1, max_attempts))

    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            if e.code in allowed_statuses:
                try:
                    parsed = json.loads(err_body) if err_body else {}
                except json.JSONDecodeError:
                    parsed = {"raw": err_body}
                return e.code, parsed
            if is_get and e.code in TRANSIENT_HTTP_STATUSES and attempt < attempts:
                delay = 2**attempt
                print(
                    f"ASC API {method} {path} returned HTTP {e.code}, retrying in {delay}s ({attempt}/{attempts})...",
                    file=sys.stderr,
                )
                time.sleep(delay)
                continue
            raise SystemExit(f"ASC API {method} {path} failed with HTTP {e.code}: {err_body}") from e
        except TRANSIENT_NET_ERRORS as e:
            if attempt < attempts:
                delay = 2**attempt
                print(
                    f"ASC API {method} {path} transient network error ({type(e).__name__}: {e}), "
                    f"retrying in {delay}s ({attempt}/{attempts})...",
                    file=sys.stderr,
                )
                time.sleep(delay)
                continue
            raise SystemExit(
                f"ASC API {method} {path} network error after {attempts} attempts: {e}"
            ) from e
    raise SystemExit(f"ASC API {method} {path} exhausted retries")


def asc_request(
    method: str,
    path: str,
    token: str,
    body: dict | None = None,
) -> dict:
    _, data = asc_request_raw(method, path, token, body=body)
    return data


def asc_list_all(path: str, token: str) -> list[dict]:
    items: list[dict] = []
    next_url: str | None = path
    while next_url:
        resp = asc_request("GET", next_url, token)
        items.extend(resp.get("data", []))
        next_url = resp.get("links", {}).get("next")
    return items


def normalize_hex_serial(serial: str) -> str:
    s = serial.strip()
    if "=" in s:
        s = s.split("=", 1)[1].strip()
    s = s.replace(":", "").replace(" ", "").replace("-", "")
    if s.lower().startswith("0x"):
        s = s[2:]
    s = s.lstrip("0").upper()
    return s or "0"


def _parse_iso_utc(raw: str | None) -> dt.datetime | None:
    if not raw:
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _is_not_expired(expiration_raw: str | None, min_margin_seconds: int = 3600) -> bool:
    exp = _parse_iso_utc(expiration_raw)
    if exp is None:
        return True
    now = dt.datetime.now(dt.timezone.utc)
    return exp > now + dt.timedelta(seconds=min_margin_seconds)


def cmd_next_build(args: argparse.Namespace) -> int:
    token = make_asc_jwt(args.key_id, args.issuer_id, Path(args.p8))
    q = urllib.parse.urlencode({"filter[app]": args.app_id, "sort": "-uploadedDate", "limit": "200"})
    builds = asc_list_all(f"/builds?{q}", token)
    max_build = 0
    for item in builds:
        v = str(item.get("attributes", {}).get("version", "")).strip()
        if v.isdigit():
            max_build = max(max_build, int(v))
    next_num = max_build + 1
    print(f"[ok] highest TestFlight build={max_build} -> next={next_num}", file=sys.stderr)
    print(next_num)
    return 0


def _find_bundle_id_resource(bundle_id: str, token: str) -> dict:
    q = urllib.parse.urlencode({"filter[identifier]": bundle_id, "limit": "200"})
    items = asc_list_all(f"/bundleIds?{q}", token)
    for item in items:
        if item.get("attributes", {}).get("identifier") == bundle_id:
            return item
    raise SystemExit(
        f"Bundle ID '{bundle_id}' not found in App Store Connect. "
        f"Please register it under Certificates, Identifiers & Profiles first."
    )


def _find_distribution_certificate(cert_serial: str, token: str) -> dict:
    target = normalize_hex_serial(cert_serial)
    certs = asc_list_all("/certificates?limit=200", token)

    available_dist: list[str] = []
    for cert in certs:
        attrs = cert.get("attributes", {})
        ctype = str(attrs.get("certificateType", "")).upper()
        if ctype not in DIST_CERT_TYPES:
            continue
        raw_serial = str(attrs.get("serialNumber", ""))
        norm = normalize_hex_serial(raw_serial)
        available_dist.append(f"{ctype}:{norm}")
        if norm == target:
            exp = attrs.get("expirationDate")
            if not _is_not_expired(exp, min_margin_seconds=300):
                raise SystemExit(
                    f"Matched distribution certificate {cert['id']} (serial={norm}), "
                    f"but it is expired or expiring immediately (expirationDate={exp})"
                )
            print(
                f"[ok] matched ASC certificate id={cert['id']} type={ctype} serial={norm} exp={exp}",
                file=sys.stderr,
            )
            return cert

    raise SystemExit(
        f"No active DISTRIBUTION/IOS_DISTRIBUTION certificate matching serial '{target}' found in ASC. "
        f"Available distribution certificates: {available_dist}"
    )


def _delete_conflicting_named_profiles(profile_name: str, token: str) -> None:
    q = urllib.parse.urlencode({"filter[name]": profile_name, "limit": "200"})
    existing = asc_list_all(f"/profiles?{q}", token)
    for prof in existing:
        if prof.get("attributes", {}).get("name") == profile_name:
            pid = prof["id"]
            asc_request("DELETE", f"/profiles/{pid}", token)
            print(f"[ok] deleted stale profile '{profile_name}' ({pid})", file=sys.stderr)


def cmd_ensure_profile(args: argparse.Namespace) -> int:
    token = make_asc_jwt(args.key_id, args.issuer_id, Path(args.p8))
    bundle_id = args.bundle_id.strip()
    output_dir = Path(args.output_dir)
    desired_name = (args.profile_name or f"CI AppStore {bundle_id}").strip()

    bid_res = _find_bundle_id_resource(bundle_id, token)
    bid_id = bid_res["id"]
    print(f"[ok] found ASC bundleId '{bundle_id}' ({bid_id})", file=sys.stderr)

    cert_res = _find_distribution_certificate(args.cert_serial, token)
    cert_id = cert_res["id"]

    # Inspect existing profiles bound to this bundle ID
    existing_profiles = asc_list_all(f"/bundleIds/{bid_id}/profiles?limit=200", token)
    reusable_candidates: list[tuple[int, str, dict]] = []

    for prof in existing_profiles:
        attrs = prof.get("attributes", {})
        if attrs.get("profileType") != "IOS_APP_STORE":
            continue
        if attrs.get("profileState") != "ACTIVE":
            continue
        if not attrs.get("profileContent"):
            continue
        if not _is_not_expired(attrs.get("expirationDate"), min_margin_seconds=24 * 3600):
            continue

        pid = prof["id"]
        prof_certs = asc_list_all(f"/profiles/{pid}/certificates?limit=200", token)
        if any(c.get("id") == cert_id for c in prof_certs):
            name_match_priority = 1 if attrs.get("name") == desired_name else 0
            exp_key = str(attrs.get("expirationDate") or "")
            reusable_candidates.append((name_match_priority, exp_key, prof))

    reused = False
    if reusable_candidates:
        reusable_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        selected = reusable_candidates[0][2]
        reused = True
        print(
            f"[ok] reusing active IOS_APP_STORE profile '{selected['attributes'].get('name')}' "
            f"(id={selected['id']}, uuid={selected['attributes'].get('uuid')})",
            file=sys.stderr,
        )
    else:
        _delete_conflicting_named_profiles(desired_name, token)
        create_body = {
            "data": {
                "type": "profiles",
                "attributes": {
                    "name": desired_name,
                    "profileType": "IOS_APP_STORE",
                },
                "relationships": {
                    "bundleId": {"data": {"type": "bundleIds", "id": bid_id}},
                    "certificates": {"data": [{"type": "certificates", "id": cert_id}]},
                },
            }
        }
        status, resp = asc_request_raw(
            "POST",
            "/profiles",
            token,
            body=create_body,
            allowed_statuses=(409,),
        )
        if status == 409:
            fallback_name = f"{desired_name} {normalize_hex_serial(args.cert_serial)[-6:]}"
            print(
                f"[warn] profile name '{desired_name}' conflicted (HTTP 409), retrying with '{fallback_name}'",
                file=sys.stderr,
            )
            _delete_conflicting_named_profiles(fallback_name, token)
            create_body["data"]["attributes"]["name"] = fallback_name
            resp = asc_request("POST", "/profiles", token, body=create_body)

        selected = resp.get("data") or {}
        if not selected.get("attributes", {}).get("profileContent"):
            raise SystemExit(f"ASC POST /profiles returned unexpected payload: {json.dumps(resp)}")
        print(
            f"[ok] created IOS_APP_STORE profile '{selected['attributes'].get('name')}' "
            f"(id={selected.get('id')}, uuid={selected['attributes'].get('uuid')})",
            file=sys.stderr,
        )

    attrs = selected["attributes"]
    prof_name = str(attrs["name"])
    prof_uuid = str(attrs["uuid"])
    prof_bytes = base64.b64decode(attrs["profileContent"])

    output_dir.mkdir(parents=True, exist_ok=True)
    prof_path = output_dir / f"{prof_uuid}.mobileprovision"
    prof_path.write_bytes(prof_bytes)
    print(f"[ok] wrote provisioning profile to {prof_path} ({len(prof_bytes)} B)", file=sys.stderr)

    print(
        json.dumps(
            {
                "name": prof_name,
                "uuid": prof_uuid,
                "path": str(prof_path),
                "bundleId": bundle_id,
                "profileId": selected.get("id"),
                "reused": reused,
            },
            ensure_ascii=False,
        )
    )
    return 0


def cmd_wait_valid(args: argparse.Namespace) -> int:
    deadline = time.time() + int(args.timeout_seconds)
    build_str = str(args.build_number).strip()
    version_str = str(args.marketing_version).strip()
    q = urllib.parse.urlencode(
        {
            "filter[app]": args.app_id,
            "filter[version]": build_str,
            "filter[preReleaseVersion.version]": version_str,
            "limit": "5",
        }
    )

    while time.time() < deadline:
        token = make_asc_jwt(args.key_id, args.issuer_id, Path(args.p8))
        resp = asc_request("GET", f"/builds?{q}", token)
        items = resp.get("data", [])
        if items:
            item = items[0]
            build_id = item["id"]
            state = item.get("attributes", {}).get("processingState", "UNKNOWN")
            print(f"[poll] build {version_str} ({build_str}) id={build_id} state={state}", file=sys.stderr)
            if state == "VALID":
                print(build_id)
                return 0
            if state in ("FAILED", "INVALID"):
                raise SystemExit(f"ASC build {version_str} ({build_str}) ended in state={state}")
        else:
            print(f"[poll] waiting for build {version_str} ({build_str}) to appear in ASC...", file=sys.stderr)
        time.sleep(20)

    raise SystemExit(f"Timed out waiting for build {version_str} ({build_str}) to reach VALID")


def cmd_set_notes(args: argparse.Namespace) -> int:
    notes = (args.notes or "").strip()
    if not notes:
        print("[skip] no beta test notes provided", file=sys.stderr)
        return 0
    token = make_asc_jwt(args.key_id, args.issuer_id, Path(args.p8))
    build_id = args.build_id.strip()
    locale = args.locale.strip()

    existing = asc_request("GET", f"/builds/{build_id}/betaBuildLocalizations", token)
    loc_id = None
    for item in existing.get("data", []):
        if item.get("attributes", {}).get("locale") == locale:
            loc_id = item["id"]
            break

    if loc_id:
        asc_request(
            "PATCH",
            f"/betaBuildLocalizations/{loc_id}",
            token,
            body={
                "data": {
                    "type": "betaBuildLocalizations",
                    "id": loc_id,
                    "attributes": {"whatsNew": notes},
                }
            },
        )
        print(f"[ok] updated betaBuildLocalizations ({locale}) for build {build_id}", file=sys.stderr)
    else:
        asc_request(
            "POST",
            "/betaBuildLocalizations",
            token,
            body={
                "data": {
                    "type": "betaBuildLocalizations",
                    "attributes": {"locale": locale, "whatsNew": notes},
                    "relationships": {
                        "build": {"data": {"type": "builds", "id": build_id}},
                    },
                }
            },
        )
        print(f"[ok] created betaBuildLocalizations ({locale}) for build {build_id}", file=sys.stderr)
    return 0


def _find_external_group(app_id: str, group_name: str | None, token: str) -> dict:
    groups = asc_list_all(f"/apps/{app_id}/betaGroups?limit=200", token)
    external_groups = [
        g for g in groups if not g.get("attributes", {}).get("isInternalGroup", False)
    ]
    if not external_groups:
        raise SystemExit(f"No external betaGroup (isInternalGroup=false) found for app {app_id}")

    requested = (group_name or "").strip()
    if requested:
        for g in external_groups:
            if g.get("attributes", {}).get("name") == requested:
                return g
        available = [g.get("attributes", {}).get("name", "") for g in external_groups]
        raise SystemExit(
            f"External betaGroup '{requested}' not found for app {app_id}; available: {available}"
        )

    for g in external_groups:
        if g.get("attributes", {}).get("name") == "外部测试":
            return g

    fallback = external_groups[0]
    fallback_name = fallback.get("attributes", {}).get("name", "")
    print(
        f"[warn] external betaGroup '外部测试' not found, falling back to '{fallback_name}' ({fallback['id']})",
        file=sys.stderr,
    )
    return fallback


def cmd_distribute_external(args: argparse.Namespace) -> int:
    token = make_asc_jwt(args.key_id, args.issuer_id, Path(args.p8))
    build_id = args.build_id.strip()

    group = _find_external_group(args.app_id, args.group_name, token)
    group_id = group["id"]
    group_attrs = group.get("attributes", {})
    group_name = group_attrs.get("name", "")
    public_link = group_attrs.get("publicLink") or ""
    link_hint = f" link={public_link}" if public_link else ""
    print(f"[ok] target external betaGroup: {group_name} ({group_id}){link_hint}", file=sys.stderr)

    locs = asc_request("GET", f"/builds/{build_id}/betaBuildLocalizations", token).get("data", [])
    if not any((item.get("attributes", {}).get("whatsNew") or "").strip() for item in locs):
        print(
            f"[warn] build {build_id} has no non-empty betaBuildLocalizations; "
            "Apple recommends calling set-notes before external distribution",
            file=sys.stderr,
        )

    rel_status, rel_resp = asc_request_raw(
        "POST",
        f"/betaGroups/{group_id}/relationships/builds",
        token,
        body={"data": [{"type": "builds", "id": build_id}]},
        allowed_statuses=(409,),
    )
    if rel_status == 409:
        existing_builds = asc_list_all(
            f"/betaGroups/{group_id}/relationships/builds?limit=200", token
        )
        if not any(item.get("id") == build_id for item in existing_builds):
            raise SystemExit(
                f"ASC API POST /betaGroups/{group_id}/relationships/builds failed with HTTP 409: "
                f"{json.dumps(rel_resp, ensure_ascii=False)}"
            )
        print(
            f"[ok] build {build_id} already in external group {group_name} ({group_id}) (HTTP 409)",
            file=sys.stderr,
        )
    else:
        print(
            f"[ok] added build {build_id} to external group {group_name} ({group_id}) (HTTP {rel_status})",
            file=sys.stderr,
        )

    detail = asc_request("GET", f"/builds/{build_id}/buildBetaDetail", token)
    ext_state = detail.get("data", {}).get("attributes", {}).get("externalBuildState", "UNKNOWN")
    print(f"[info] externalBuildState={ext_state} for build {build_id}", file=sys.stderr)

    if ext_state == "READY_FOR_BETA_SUBMISSION":
        sub_status, sub_resp = asc_request_raw(
            "POST",
            "/betaAppReviewSubmissions",
            token,
            body={
                "data": {
                    "type": "betaAppReviewSubmissions",
                    "relationships": {
                        "build": {"data": {"type": "builds", "id": build_id}},
                    },
                }
            },
            allowed_statuses=(409,),
        )
        if sub_status == 409:
            check_status, check_resp = asc_request_raw(
                "GET",
                f"/builds/{build_id}/betaAppReviewSubmission",
                token,
                allowed_statuses=(404,),
            )
            if check_status != 200 or not check_resp.get("data"):
                raise SystemExit(
                    f"ASC API POST /betaAppReviewSubmissions failed with HTTP 409: "
                    f"{json.dumps(sub_resp, ensure_ascii=False)}"
                )
            print(
                f"[ok] betaAppReviewSubmission already exists for build {build_id} (HTTP 409)",
                file=sys.stderr,
            )
        else:
            print(
                f"[ok] submitted build {build_id} to betaAppReviewSubmissions (HTTP {sub_status})",
                file=sys.stderr,
            )

        time.sleep(4)
        detail = asc_request("GET", f"/builds/{build_id}/buildBetaDetail", token)
        ext_state = detail.get("data", {}).get("attributes", {}).get("externalBuildState", "UNKNOWN")
        print(f"[ok] refreshed externalBuildState={ext_state} for build {build_id}", file=sys.stderr)
    else:
        print(
            f"[skip] betaAppReviewSubmissions not required (externalBuildState={ext_state})",
            file=sys.stderr,
        )

    if args.json:
        print(
            json.dumps(
                {
                    "buildId": build_id,
                    "groupId": group_id,
                    "groupName": group_name,
                    "publicLink": public_link or None,
                    "externalBuildState": ext_state,
                },
                ensure_ascii=False,
            )
        )
    else:
        print(ext_state)
    return 0


def add_auth_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--key-id", required=True)
    p.add_argument("--issuer-id", required=True)
    p.add_argument("--p8", required=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_next = sub.add_parser("next-build")
    add_auth_args(p_next)
    p_next.add_argument("--app-id", required=True)
    p_next.set_defaults(func=cmd_next_build)

    p_prof = sub.add_parser("ensure-profile")
    add_auth_args(p_prof)
    p_prof.add_argument("--bundle-id", required=True)
    p_prof.add_argument("--cert-serial", required=True)
    p_prof.add_argument("--output-dir", required=True)
    p_prof.add_argument("--profile-name", default=None)
    p_prof.set_defaults(func=cmd_ensure_profile)

    p_wait = sub.add_parser("wait-valid")
    add_auth_args(p_wait)
    p_wait.add_argument("--app-id", required=True)
    p_wait.add_argument("--marketing-version", required=True)
    p_wait.add_argument("--build-number", required=True)
    p_wait.add_argument("--timeout-seconds", default="1200")
    p_wait.set_defaults(func=cmd_wait_valid)

    p_notes = sub.add_parser("set-notes")
    add_auth_args(p_notes)
    p_notes.add_argument("--build-id", required=True)
    p_notes.add_argument("--locale", default="zh-Hans")
    p_notes.add_argument("--notes", required=True)
    p_notes.set_defaults(func=cmd_set_notes)

    p_ext = sub.add_parser("distribute-external")
    add_auth_args(p_ext)
    p_ext.add_argument("--app-id", required=True)
    p_ext.add_argument("--build-id", required=True)
    p_ext.add_argument("--group-name", default=None)
    p_ext.add_argument("--json", action="store_true")
    p_ext.set_defaults(func=cmd_distribute_external)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

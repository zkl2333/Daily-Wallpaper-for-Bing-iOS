#!/usr/bin/env python3
"""Static security and integrity gate for Daily Wallpaper for Bing iOS CI.

Pure Python 3 standard library (zero external dependencies).
"""

from __future__ import annotations

import plistlib
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PBXPROJ_PATH = REPO_ROOT / "DailyWallpaperForBing.xcodeproj" / "project.pbxproj"
PROJECT_YML_PATH = REPO_ROOT / "project.yml"
PRIVACY_PATH = REPO_ROOT / "Shared" / "PrivacyInfo.xcprivacy"

EXPECTED_APP_BUNDLE_ID = "com.zkl2333.dailywallpaper"
EXPECTED_WIDGET_BUNDLE_ID = "com.zkl2333.dailywallpaper.widget"
EXPECTED_TESTS_BUNDLE_ID = "com.zkl2333.dailywallpaper.tests"
EXPECTED_BUNDLE_PREFIX = "com.zkl2333"

FORBIDDEN_PBXPROJ_TOKENS = (
    "PBXShellScriptBuildPhase",
    "shellScript",
)

FORBIDDEN_PROJECT_YML_KEYS = (
    "preBuildScripts",
    "postBuildScripts",
    "preCompileScripts",
    "postCompileScripts",
    "preGenCommand",
    "postGenCommand",
)

FORBIDDEN_SCHEME_TOKENS = (
    "ExecutionAction",
    "PreActions",
    "PostActions",
    "ActionContent",
)

REQUIRED_PRIVACY_API_CATEGORIES = {
    "NSPrivacyAccessedAPICategoryUserDefaults",
    "NSPrivacyAccessedAPICategoryFileTimestamp",
}


def check_pbxproj_scripts_and_signing(errors: list[str]) -> None:
    if not PBXPROJ_PATH.is_file():
        errors.append(f"Missing Xcode project file: {PBXPROJ_PATH}")
        return

    text = PBXPROJ_PATH.read_text(encoding="utf-8")

    # 1. No custom shell script build phases
    for token in FORBIDDEN_PBXPROJ_TOKENS:
        if token in text:
            errors.append(f"project.pbxproj contains forbidden shell script token: {token}")

    # 6. No hardcoded legacy iPhone Developer signing identity
    if re.search(r'CODE_SIGN_IDENTITY\s*=\s*"?iPhone Developer"?\s*;', text):
        errors.append('project.pbxproj contains hardcoded CODE_SIGN_IDENTITY = "iPhone Developer"')

    # 5a. Bundle identifiers in XCBuildConfiguration blocks
    config_blocks = re.findall(
        r"isa\s*=\s*XCBuildConfiguration;\s*buildSettings\s*=\s*\{(.*?)\};",
        text,
        flags=re.DOTALL,
    )
    app_ids: list[str] = []
    widget_ids: list[str] = []
    all_ids: list[str] = []

    for block in config_blocks:
        bid_match = re.search(r'PRODUCT_BUNDLE_IDENTIFIER\s*=\s*"?([^";\s]+)"?\s*;', block)
        if not bid_match:
            continue
        bid = bid_match.group(1)
        all_ids.append(bid)
        if re.search(r'INFOPLIST_FILE\s*=\s*"?App/Info\.plist"?\s*;', block):
            app_ids.append(bid)
        elif re.search(r'INFOPLIST_FILE\s*=\s*"?Widget/Info\.plist"?\s*;', block):
            widget_ids.append(bid)

    if len(app_ids) < 2 or any(bid != EXPECTED_APP_BUNDLE_ID for bid in app_ids):
        errors.append(
            f"project.pbxproj App bundle ID mismatch: expected >=2 '{EXPECTED_APP_BUNDLE_ID}', got {app_ids}"
        )
    if len(widget_ids) < 2 or any(bid != EXPECTED_WIDGET_BUNDLE_ID for bid in widget_ids):
        errors.append(
            f"project.pbxproj Widget bundle ID mismatch: expected >=2 '{EXPECTED_WIDGET_BUNDLE_ID}', got {widget_ids}"
        )

    allowed_ids = {EXPECTED_APP_BUNDLE_ID, EXPECTED_WIDGET_BUNDLE_ID, EXPECTED_TESTS_BUNDLE_ID}
    unexpected = [bid for bid in all_ids if bid not in allowed_ids]
    if unexpected:
        errors.append(f"project.pbxproj contains unexpected PRODUCT_BUNDLE_IDENTIFIER values: {unexpected}")

    # Ensure PrivacyInfo.xcprivacy is wired into both App & Widget Resources build phases
    privacy_in_resources = re.findall(r"PrivacyInfo\.xcprivacy in Resources", text)
    if len(privacy_in_resources) < 4:
        # 2 PBXBuildFile entries + 2 PBXResourcesBuildPhase references = 4 occurrences
        errors.append(
            "project.pbxproj does not appear to include PrivacyInfo.xcprivacy in both App and Widget Resources phases"
        )


def check_project_yml(errors: list[str]) -> None:
    if not PROJECT_YML_PATH.is_file():
        errors.append(f"Missing project.yml: {PROJECT_YML_PATH}")
        return

    text = PROJECT_YML_PATH.read_text(encoding="utf-8")

    # 2. No XcodeGen script / command hooks
    for key in FORBIDDEN_PROJECT_YML_KEYS:
        if re.search(rf"\b{re.escape(key)}\b", text):
            errors.append(f"project.yml contains forbidden XcodeGen hook: {key}")

    # 5b. Bundle identifiers in project.yml
    prefix_match = re.search(r"^\s*bundleIdPrefix:\s*([^\s#]+)", text, flags=re.MULTILINE)
    if not prefix_match or prefix_match.group(1).strip("\"'") != EXPECTED_BUNDLE_PREFIX:
        found = prefix_match.group(1) if prefix_match else None
        errors.append(
            f"project.yml bundleIdPrefix mismatch: expected '{EXPECTED_BUNDLE_PREFIX}', got {found!r}"
        )

    current_target: str | None = None
    in_targets = False
    target_bundle_ids: dict[str, str] = {}

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        if re.match(r"^targets:\s*$", line):
            in_targets = True
            current_target = None
            continue
        if in_targets and re.match(r"^[A-Za-z0-9_-]+:\s*", line):
            in_targets = False
            current_target = None
            continue
        if in_targets:
            t_match = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
            if t_match:
                current_target = t_match.group(1)
                continue
            bid_match = re.match(r"^\s+PRODUCT_BUNDLE_IDENTIFIER:\s*([^\s]+)\s*$", line)
            if bid_match and current_target:
                target_bundle_ids[current_target] = bid_match.group(1).strip("\"'")

    if target_bundle_ids.get("DailyWallpaperForBing") != EXPECTED_APP_BUNDLE_ID:
        errors.append(
            f"project.yml DailyWallpaperForBing bundle ID mismatch: "
            f"expected '{EXPECTED_APP_BUNDLE_ID}', got {target_bundle_ids.get('DailyWallpaperForBing')!r}"
        )
    if target_bundle_ids.get("DailyWallpaperWidgetExtension") != EXPECTED_WIDGET_BUNDLE_ID:
        errors.append(
            f"project.yml DailyWallpaperWidgetExtension bundle ID mismatch: "
            f"expected '{EXPECTED_WIDGET_BUNDLE_ID}', got {target_bundle_ids.get('DailyWallpaperWidgetExtension')!r}"
        )


def check_schemes(errors: list[str]) -> None:
    schemes = [
        p
        for p in REPO_ROOT.rglob("*.xcscheme")
        if ".git" not in p.parts
    ]
    if not schemes:
        errors.append("No .xcscheme files found in repository")
        return

    # 3. No scheme pre/post execution actions (parse XML elements precisely)
    for scheme in sorted(schemes):
        rel = scheme.relative_to(REPO_ROOT)
        try:
            tree = ET.parse(scheme)
        except ET.ParseError as exc:
            errors.append(f"Scheme {rel} is not valid XML: {exc}")
            continue

        found_forbidden: set[str] = set()
        for elem in tree.iter():
            tag = elem.tag.rsplit("}", 1)[-1]
            if tag in FORBIDDEN_SCHEME_TOKENS:
                found_forbidden.add(tag)
        for token in sorted(found_forbidden):
            errors.append(f"Scheme {rel} contains forbidden XML element: <{token}>")


def check_privacy_manifest(errors: list[str]) -> None:
    # 4. Shared/PrivacyInfo.xcprivacy valid XML plist with required API categories
    if not PRIVACY_PATH.is_file():
        errors.append(f"Missing privacy manifest: {PRIVACY_PATH}")
        return

    try:
        with PRIVACY_PATH.open("rb") as f:
            data = plistlib.load(f)
    except Exception as exc:
        errors.append(f"Failed to parse Shared/PrivacyInfo.xcprivacy with plistlib: {exc}")
        return

    if not isinstance(data, dict):
        errors.append("Shared/PrivacyInfo.xcprivacy root object must be a dictionary")
        return

    if data.get("NSPrivacyTracking") is not False:
        errors.append("Shared/PrivacyInfo.xcprivacy must declare NSPrivacyTracking = false")

    api_types = data.get("NSPrivacyAccessedAPITypes")
    if not isinstance(api_types, list):
        errors.append("Shared/PrivacyInfo.xcprivacy missing NSPrivacyAccessedAPITypes array")
        return

    found_categories: dict[str, list[str]] = {}
    for entry in api_types:
        if not isinstance(entry, dict):
            continue
        api_type = entry.get("NSPrivacyAccessedAPIType")
        reasons = entry.get("NSPrivacyAccessedAPITypeReasons")
        if isinstance(api_type, str):
            found_categories[api_type] = reasons if isinstance(reasons, list) else []

    for required in sorted(REQUIRED_PRIVACY_API_CATEGORIES):
        if required not in found_categories:
            errors.append(f"Shared/PrivacyInfo.xcprivacy missing required API category: {required}")
        elif not found_categories[required]:
            errors.append(f"Shared/PrivacyInfo.xcprivacy API category {required} has empty reasons")


def main() -> int:
    errors: list[str] = []

    check_pbxproj_scripts_and_signing(errors)
    check_project_yml(errors)
    check_schemes(errors)
    check_privacy_manifest(errors)

    if errors:
        print("[FAIL] CI security & integrity checks failed:", file=sys.stderr)
        for idx, err in enumerate(errors, start=1):
            print(f"  {idx}. {err}", file=sys.stderr)
        return 1

    print("[OK] All CI security & integrity checks passed:")
    print("  1. project.pbxproj: no PBXShellScriptBuildPhase / shellScript")
    print("  2. project.yml: no XcodeGen script/command hooks")
    print("  3. *.xcscheme: no ExecutionAction / PreActions / PostActions / ActionContent")
    print("  4. Shared/PrivacyInfo.xcprivacy: valid plist with UserDefaults & FileTimestamp declarations")
    print(
        f"  5. Bundle IDs locked: app={EXPECTED_APP_BUNDLE_ID}, widget={EXPECTED_WIDGET_BUNDLE_ID}"
    )
    print('  6. project.pbxproj: no hardcoded CODE_SIGN_IDENTITY = "iPhone Developer"')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

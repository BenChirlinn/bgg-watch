#!/usr/bin/env python3
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
import xml.etree.ElementTree as ET

import requests

BGG_XMLAPI2 = "https://boardgamegeek.com/xmlapi2"
BGG_XMLAPI1 = "https://boardgamegeek.com/xmlapi"
STATE_DIR = Path(os.getenv("STATE_DIR", ".state"))
STATE_FILE = STATE_DIR / "seen_matches.json"


def env(name: str, default: Optional[str] = None, required: bool = False) -> str:
    value = os.getenv(name, default)
    if required and not value:
        raise SystemExit(f"Missing required environment variable: {name}")
    return value or ""


def headers() -> Dict[str, str]:
    h = {
        "User-Agent": env("USER_AGENT", "bgg-watch/1.0"),
        "Accept": "application/xml,text/xml;q=0.9,*/*;q=0.8",
    }
    token = os.getenv("BGG_BEARER_TOKEN")
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def get_xml(url: str, params: Optional[Dict[str, str]] = None, max_attempts: int = 8) -> ET.Element:
    delay = int(os.getenv("BGG_REQUEST_DELAY_SECONDS", "5"))
    for attempt in range(1, max_attempts + 1):
        resp = requests.get(url, params=params, headers=headers(), timeout=60)
        if resp.status_code == 202:
            if attempt == max_attempts:
                raise RuntimeError(f"BGG returned 202 too many times for {resp.url}")
            time.sleep(delay)
            continue
        if resp.status_code in (500, 503):
            if attempt == max_attempts:
                raise RuntimeError(f"BGG busy/rate-limited for {resp.url}: {resp.status_code}")
            time.sleep(delay)
            continue
        resp.raise_for_status()
        try:
            return ET.fromstring(resp.content)
        except ET.ParseError as exc:
            raise RuntimeError(f"Failed to parse XML from {resp.url}: {exc}") from exc
    raise RuntimeError(f"Exhausted retries for {url}")


def normalize_title(title: str) -> str:
    t = title.strip().lower()
    t = re.sub(r"\s+", " ", t)
    return t


def load_state() -> Dict[str, Dict[str, str]]:
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def save_state(state: Dict[str, Dict[str, str]]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True))


def fetch_collection_games(username: str, filter_name: str) -> Dict[str, Dict[str, str]]:
    allowed = {"wishlist", "wanttoplay", "want", "wanttobuy", "preordered"}
    if filter_name not in allowed:
        raise SystemExit(f"Unsupported BGG collection filter: {filter_name}")

    params = {
        "username": username,
        filter_name: "1",
        "brief": "1",
        "excludesubtype": "boardgameexpansion",
    }
    root = get_xml(f"{BGG_XMLAPI2}/collection", params=params)

    games: Dict[str, Dict[str, str]] = {}
    for item in root.findall("item"):
        objectid = item.attrib.get("objectid", "").strip()
        name_node = item.find("name")
        title = (name_node.text or "").strip() if name_node is not None else ""
        if not objectid or not title:
            continue
        games[objectid] = {
            "id": objectid,
            "name": title,
            "norm": normalize_title(title),
        }
    return games


def fetch_geeklist_games(geeklist_id: str) -> List[Dict[str, str]]:
    root = get_xml(f"{BGG_XMLAPI1}/geeklist/{geeklist_id}")
    matches: List[Dict[str, str]] = []
    for item in root.findall("item"):
        objectid = (item.attrib.get("objectid") or item.attrib.get("thingid") or "").strip()
        title = (item.attrib.get("objectname") or item.attrib.get("thingname") or "").strip()
        item_id = (item.attrib.get("id") or "").strip()

        if not title:
            title_node = item.find("./body")
            if title_node is not None and title_node.text:
                title = title_node.text.strip().split("\n", 1)[0][:200]

        if objectid and title:
            matches.append({
                "item_id": item_id,
                "id": objectid,
                "name": title,
                "norm": normalize_title(title),
            })
    return matches


def intersect(wanted: Dict[str, Dict[str, str]], geeklist: List[Dict[str, str]]) -> List[Dict[str, str]]:
    wanted_ids: Set[str] = set(wanted.keys())
    wanted_names: Dict[str, Dict[str, str]] = {v["norm"]: v for v in wanted.values()}

    out: List[Dict[str, str]] = []
    for entry in geeklist:
        wanted_match = None
        if entry["id"] in wanted_ids:
            wanted_match = wanted[entry["id"]]
        elif entry["norm"] in wanted_names:
            wanted_match = wanted_names[entry["norm"]]

        if wanted_match:
            out.append({
                "game_id": wanted_match["id"],
                "game_name": wanted_match["name"],
                "geeklist_item_id": entry.get("item_id", ""),
            })
    return out


def build_message(username: str, geeklist_id: str, collection_filter: str, new_matches: List[Dict[str, str]]) -> str:
    lines = [
        f"BGG match found for {username} ({collection_filter})",
        f"GeekList: https://boardgamegeek.com/geeklist/{geeklist_id}",
        "",
    ]
    for match in new_matches:
        entry_url = f"https://boardgamegeek.com/geeklist/item/{match['geeklist_item_id']}" if match["geeklist_item_id"] else f"https://boardgamegeek.com/boardgame/{match['game_id']}"
        game_url = f"https://boardgamegeek.com/boardgame/{match['game_id']}"
        lines.append(f"- {match['game_name']}")
        lines.append(f"  Game: {game_url}")
        lines.append(f"  GeekList entry: {entry_url}")
    return "\n".join(lines)


def post_webhook(message: str) -> None:
    webhook = os.getenv("ALERT_WEBHOOK_URL")
    if not webhook:
        print(message)
        return

    payload = {"text": message, "content": message, "message": message}
    resp = requests.post(webhook, json=payload, timeout=30)
    if resp.status_code >= 400:
        raise RuntimeError(f"Webhook failed: {resp.status_code} {resp.text[:500]}")


def post_ntfy(message: str) -> bool:
    topic = os.getenv("NTFY_TOPIC")
    if not topic:
        return False
    title = os.getenv("NTFY_TITLE", "BGG match found")
    url = f"https://ntfy.sh/{topic}"
    resp = requests.post(url, data=message.encode("utf-8"), headers={"Title": title}, timeout=30)
    if resp.status_code >= 400:
        raise RuntimeError(f"ntfy failed: {resp.status_code} {resp.text[:500]}")
    return True


def main() -> int:
    username = env("BGG_USERNAME", required=True)
    geeklist_id = env("BGG_GEEKLIST_ID", required=True)
    collection_filter = env("BGG_COLLECTION_FILTER", "wishlist")
    dry_run = env("DRY_RUN", "0") == "1"

    wanted = fetch_collection_games(username, collection_filter)
    geeklist = fetch_geeklist_games(geeklist_id)
    current_matches = intersect(wanted, geeklist)

    state = load_state()
    old_keys = set(state.keys())
    current_keys = {f"{m['game_id']}:{m['geeklist_item_id']}" for m in current_matches}

    new_matches = []
    for match in current_matches:
        key = f"{match['game_id']}:{match['geeklist_item_id']}"
        if key not in old_keys:
            new_matches.append(match)
        state[key] = match

    removed_keys = old_keys - current_keys
    for key in removed_keys:
        state.pop(key, None)

    save_state(state)

    summary = {
        "username": username,
        "collection_filter": collection_filter,
        "geeklist_id": geeklist_id,
        "wanted_count": len(wanted),
        "geeklist_count": len(geeklist),
        "match_count": len(current_matches),
        "new_match_count": len(new_matches),
    }
    print(json.dumps(summary, indent=2))

    if dry_run or not new_matches:
        return 0

    message = build_message(username, geeklist_id, collection_filter, new_matches)
    delivered = False
    if os.getenv("NTFY_TOPIC"):
        post_ntfy(message)
        delivered = True
    if os.getenv("ALERT_WEBHOOK_URL"):
        post_webhook(message)
        delivered = True
    if not delivered:
        print(message)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise

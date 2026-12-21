import argparse
import datetime
import json
import logging
import re
import shutil
from pathlib import Path
from typing import Iterable, List, Set

if __package__:
    from .status_bulletins import recent_bulletin_refs
else:
    from status_bulletins import recent_bulletin_refs


def record_in_force(current: Path, source: str, ids: Iterable[str],
                    observed: datetime.datetime) -> None:
    """Replace this source's positive evidence only after a successful scrape."""
    current.mkdir(parents=True, exist_ok=True)
    path = current / f".in_force_{source}"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"observed": observed.isoformat(), "ids": sorted(set(ids))},
                              ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def recent_in_force(current: Path, cutoff: datetime.datetime, now: datetime.datetime) -> dict[str, str]:
    confirmed: dict[str, str] = {}
    for path in current.glob(".in_force_*"):
        if path.suffix == ".tmp":
            continue
        record = json.loads(path.read_bytes())
        observed = datetime.datetime.fromisoformat(record["observed"])
        if cutoff < observed <= now:
            day = observed.astimezone(datetime.timezone.utc).date().isoformat()
            for identity in record["ids"]:
                confirmed[identity] = max(day, confirmed.get(identity, ""))
    return confirmed


def warning_id(feature: dict) -> str:
    props = feature.get("properties") or {}
    identity = props.get("parent_id") or props.get("msg_id") or feature.get("id")
    return identity if isinstance(identity, str) else ""


def identify_year(filename: str) -> str:
    """
    Extract year from filename.
    Matches:
      - *_2024.json -> 2024
      - *_24.json -> 2024
    """
    # Check for 4 digit year at end of filename (before .json)
    m4 = re.search(r"_(\d{4})\.json$", filename)
    if m4:
        return m4.group(1)

    # Check for 2 digit year at end of filename
    m2 = re.search(r"_(\d{2})\.json$", filename)
    if m2:
        return f"20{m2.group(1)}"

    # Check for grouped feature filenames like *_26_grp1.json
    m2_grp = re.search(r"_(\d{2})_grp\d+\.json$", filename)
    if m2_grp:
        return f"20{m2_grp.group(1)}"

    # Check for grouped feature filenames with 4-digit year, if any.
    m4_grp = re.search(r"_(\d{4})_grp\d+\.json$", filename)
    if m4_grp:
        return m4_grp.group(1)

    return "unknown"


def move_to_history(filename: str, current_dir: Path, history_dir_base: Path):
    year = identify_year(filename)
    # Target structure: history/<year>/navwarns/
    # Or history/<year>/prips/ if it came from prips?
    # The user said "old (obsolete) messages are in the history dir".

    # If the file is a prip (starts with PRIP), maybe put in history/<year>/prips?
    # If standard navwarn, history/<year>/navwarns?

    if filename.startswith("PRIP"):
        dest_subdir = "prips"
    else:
        dest_subdir = "navwarns"

    dest_dir = history_dir_base / year / dest_subdir
    dest_dir.mkdir(parents=True, exist_ok=True)

    src = current_dir / filename
    dst = dest_dir / filename

    logging.info(f"Moving obsolete message {filename} to {dest_dir}")
    try:
        shutil.move(str(src), str(dst))
    except Exception as e:
        logging.error(f"Failed to move {src} to {dst}: {e}")


def cleanup(
    active_files: Set[str],
    current_dir: Path,
    file_pattern: str,
    history_dir_base: Path = Path("history"),
) -> None:
    """Move files not in active_files to history."""
    if not current_dir.exists():
        return

    logging.info(f"Cleaning up {current_dir} matching {file_pattern}...")

    for file_path in current_dir.glob(file_pattern):
        filename = file_path.name
        if filename not in active_files:
            move_to_history(filename, current_dir, history_dir_base)


def _read_features(path: Path) -> list:
    try:
        d = json.loads(path.read_text())
    except (ValueError, OSError) as exc:
        logging.warning("Skipping unreadable warning %s: %s", path, exc)
        return []
    if not isinstance(d, dict):
        return []
    if d.get("type") == "Feature":
        return [d]
    elif d.get("type") == "FeatureCollection":
        feats = d.get("features") or []
        return feats if isinstance(feats, list) else []
    return []


def _past_stale_cutoff(props: dict, cutoff: datetime.datetime) -> bool:
    start = props.get("valid_from")
    if props.get("valid_until") is not None or not isinstance(start, str):
        return False
    try:
        stamp = datetime.datetime.fromisoformat(start.replace("Z", "+00:00"))
    except ValueError:
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=datetime.timezone.utc)
    return stamp <= cutoff


def remove_stale_no_expiry(
    current_dirs: List[Path],
    max_age_days: int = 90,
    history_dir_base: Path = Path("history"),
    dry_run: bool = False,
) -> List[Path]:
    """Move feature files with no valid_until whose valid_from exceeds max_age_days.

    Returns list of paths that were moved (or would be moved in dry-run).
    """
    now = datetime.datetime.now(tz=datetime.timezone.utc)
    cutoff = now - datetime.timedelta(days=max_age_days)
    moved: List[Path] = []

    for current_dir in current_dirs:
        if not current_dir.exists():
            continue
        confirmed = set(recent_in_force(current_dir.parent, cutoff, now))
        candidates: dict[Path, set[str]] = {}
        for file_path in sorted(current_dir.glob("*.json")):
            features = _read_features(file_path)
            if not features:
                continue
            for feature in features:
                if isinstance(feature, dict) and isinstance(feature.get("properties"), dict):
                    confirmed.update(recent_bulletin_refs(feature, cutoff, now))
            if all(isinstance(f, dict) and isinstance(f.get("properties"), dict)
                   and _past_stale_cutoff(f["properties"], cutoff) for f in features):
                candidates[file_path] = {warning_id(f) for f in features}
        for file_path, ids in candidates.items():
            if ids.isdisjoint(confirmed):
                logging.info("Stale no-expiry: %s", file_path.name)
                if not dry_run:
                    move_to_history(file_path.name, current_dir, history_dir_base)
                moved.append(file_path)

    return moved


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(
        description="Remove stale no-expiry warning files from current/."
    )
    parser.add_argument(
        "--stale",
        type=int,
        default=90,
        metavar="DAYS",
        help="Move files with no valid_until older than DAYS days (default: 90)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be moved without moving anything",
    )
    parser.add_argument(
        "--history-dir",
        default="history",
        metavar="DIR",
        help="Base history directory (default: history)",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    dirs = [
        repo_root / "current" / "navwarns",
        repo_root / "current" / "prips",
    ]
    moved = remove_stale_no_expiry(
        dirs,
        max_age_days=args.stale,
        history_dir_base=repo_root / args.history_dir,
        dry_run=args.dry_run,
    )
    action = "Would move" if args.dry_run else "Moved"
    print(f"{action} {len(moved)} stale file(s).")

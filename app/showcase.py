"""Showcase_Entries: finished Jobs the account owner shows every signed-in Account, with the
footage's licence and credit."""

from __future__ import annotations

import json
import math
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from splatpipe.errors import PipelineError
from splatpipe.jobs import check_job_id

from app.statuses import DONE, out_prefix, read_summary, result_file
from cloud.errors import CloudError
from cloud.table import ITEM_ABSENT, ITEM_THERE, ConditionFailed, Key, Prefix, Remove, Scalar, Set

if TYPE_CHECKING:
    from splatpipe.config import Config

    from app.config import WebsiteConfig
    from app.statuses import JobView
    from cloud.aws import Aws

FOOTAGE_LICENCES = {"own": "our own video", "cc0": "CC0", "cc-by": "CC BY",
                    "cc-by-sa": "CC BY-SA", "pexels": "the Pexels licence"}
NEEDS_CREDIT = frozenset({"cc-by", "cc-by-sa"})
SHOWCASE = "showcase"
# A point's x, y and z, and the steepest a start view may look, in degrees: straight up or down.
XYZ = ("x", "y", "z")
RIGHT_ANGLE = 90
# A game Layout's fields, as docs/pumpkin-smash.md describes them.
LAYOUT_KEYS = frozenset({"version", "scene", "note", "radius", "start", "pumpkins", "bowls", "wisp",
                         "bounds", "blocks", "floor", "rounds"})
# The longest name a level of a layout's rounds may have, in characters, as the viewer keeps it.
ROUND_NAME_CHARS = 40
# What the showcase manager can do to a tour stop.
STOP_ACTIONS = ("up", "down", "remove")
@dataclass(frozen=True)
class ShowcaseEntry:
    """An entry as the table holds it. `shown` is False until an owner shows it, so an entry from
    before the public showcase, or from the CloudShell command, starts hidden. `settings` and
    `layout` are the checked JSON objects, or None when the entry has none yet. `tour_stops` are
    the owner's named views, `{name, view}`, in the order the tour walks them."""

    job_id: str
    title: str
    licence: str
    credit: str | None
    added_at: int
    shown: bool = False
    order: int = 0
    featured: bool = False
    settings: Mapping[str, Any] | None = None
    layout: Mapping[str, Any] | None = None
    tour_stops: tuple[Mapping[str, Any], ...] = ()


def entry_key(job_id: str) -> Key:
    return Key(SHOWCASE, f"job#{job_id}")


def check_entry(job_id: str, title: str, licence: str, credit: str | None,
                wc: WebsiteConfig, now: datetime) -> ShowcaseEntry:
    try:
        job_id = check_job_id(job_id)
    except PipelineError as error:
        raise CloudError(str(error)) from None
    if not title.strip() or len(title) > wc.max_title_chars or _has_control(title):
        raise CloudError(f"The title must be 1 to {wc.max_title_chars} characters with no control "
                         "characters.")
    if licence not in FOOTAGE_LICENCES:
        raise CloudError(f"{licence!r} isn't a footage licence we take. Use one of "
                         f"{', '.join(FOOTAGE_LICENCES)}.")
    if credit is not None and (len(credit) > wc.max_credit_chars or _has_control(credit)):
        raise CloudError(f"The credit must be at most {wc.max_credit_chars} characters with no "
                         "control characters.")
    if licence in NEEDS_CREDIT and not (credit or "").strip():
        raise CloudError(f"Footage under {FOOTAGE_LICENCES[licence]} needs its author's credit. Give "
                         "the author's name and where the footage came from as the credit "
                         "(--credit in CloudShell).")
    return ShowcaseEntry(job_id=job_id, title=title.strip(), licence=licence,
                         credit=credit.strip() if credit else None, added_at=int(now.timestamp()))


def add_entry(aws: Aws, entry: ShowcaseEntry, config: Config) -> None:
    """Add a finished Job with a splat, from the website or a laptop. An entry already there is
    refused."""
    prefix = out_prefix(entry.job_id)
    names = [key[len(prefix):] for key in aws.s3_list(prefix)]
    summary = read_summary(aws, entry.job_id)
    status = (summary or {}).get("status")
    preset = (summary or {}).get("preset")
    if status not in DONE or not isinstance(preset, str):
        raise CloudError(f"Job {entry.job_id} hasn't finished as done or done with warnings, so it "
                         "can't go in the showcase. Check its status first.")
    if result_file(names, config.step_settings("clean", preset)) is None:
        raise CloudError(f"Job {entry.job_id} has no splat in its out/ folder, so it can't go in "
                         "the showcase.")
    key = entry_key(entry.job_id)
    item: dict[str, Scalar] = {"pk": key.pk, "sk": key.sk, "title": entry.title,
                               "licence": entry.licence, "added_at": entry.added_at}
    if entry.credit:
        item["credit"] = entry.credit
    try:
        aws.table_put(item, ITEM_ABSENT)
    except ConditionFailed:
        raise CloudError(f"Job {entry.job_id} is already in the showcase. Remove it first with "
                         f"`remove {entry.job_id}`, then add it again.") from None


def read_entry(item: Mapping[str, Scalar]) -> ShowcaseEntry:
    return ShowcaseEntry(job_id=str(item["sk"])[len("job#"):], title=str(item.get("title", "")),
                         licence=str(item.get("licence", "")),
                         credit=str(item["credit"]) if "credit" in item else None,
                         added_at=int(item.get("added_at", 0)),
                         shown=item.get("shown") is True, order=_whole(item.get("order")),
                         featured=item.get("featured") is True,
                         settings=_json_object(item.get("settings")),
                         layout=_json_object(item.get("layout")),
                         tour_stops=_stored_stops(item.get("tour_stops")))


def list_entries(aws: Aws) -> list[ShowcaseEntry]:
    """Every entry, shown or hidden, in the showcase's order: by place, then newest first."""
    entries = [read_entry(item) for item in aws.table_query(SHOWCASE, Prefix("job#"))]
    entries.sort(key=lambda entry: (entry.added_at, entry.job_id), reverse=True)
    return sorted(entries, key=lambda entry: entry.order)


def shown_entries(aws: Aws) -> list[ShowcaseEntry]:
    return [entry for entry in list_entries(aws) if entry.shown]


def _whole(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _json_object(value: object) -> Mapping[str, Any] | None:
    if not isinstance(value, str):
        return None
    try:
        data = json.loads(value)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _stored_stops(value: object) -> tuple[dict[str, Any], ...]:
    """The stored tour stops, leaving out any that no longer read as a name and a view."""
    if not isinstance(value, str):
        return ()
    try:
        data = json.loads(value)
    except ValueError:
        return ()
    stops = []
    for item in data if isinstance(data, list) else []:
        if not (isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip()):
            continue
        try:
            stops.append({"name": item["name"], "view": check_view(item.get("view"))})
        except CloudError:
            continue
    return tuple(stops)


# The owner's changes
def settings_of(entry: ShowcaseEntry | None, wc: WebsiteConfig) -> dict[str, Any]:
    """The entry's viewer and game settings, every one present, the defaults filling any gap."""
    settings = {"fov": wc.showcase_fov_default, "start_view": None, "fullscreen": True,
                "tour": True, "haunted": False, "move_speed": 100, "smash": True}
    if entry is not None and entry.settings is not None:
        try:
            settings = check_settings({**settings, **entry.settings}, wc)
        except CloudError:
            pass             # a stored value that no longer fits the limits: the defaults
    return settings


def check_settings(raw: Mapping[str, Any], wc: WebsiteConfig) -> dict[str, Any]:
    """The owner's settings, checked: a whole horizontal field of view and move speed within the
    `[website]` limits, true or false for the switches, and a start view or None."""
    settings: dict[str, Any] = {}
    settings["fov"] = _in_range(raw.get("fov"), wc.showcase_fov_min, wc.showcase_fov_max,
                                "The field of view", "degrees")
    settings["move_speed"] = _in_range(raw.get("move_speed"), wc.showcase_speed_min_percent,
                                       wc.showcase_speed_max_percent, "The move speed", "percent")
    for name in ("fullscreen", "tour", "haunted", "smash"):
        if not isinstance(raw.get(name), bool):
            raise CloudError(f"The {name} setting must be on or off.")
        settings[name] = raw[name]
    view = raw.get("start_view")
    settings["start_view"] = None if view is None else check_view(view)
    return settings


def check_view(raw: object) -> dict[str, Any]:
    """A start view: a position of 3 numbers, a yaw and a pitch in degrees, looking at most
    straight up or down."""
    if not isinstance(raw, Mapping):
        raise CloudError("The start view must have a position, a yaw and a pitch.")
    position = raw.get("position")
    if not (isinstance(position, list) and len(position) == len(XYZ)
            and all(_finite(value) for value in position)):
        raise CloudError("The start view's position must be 3 numbers.")
    yaw, pitch = raw.get("yaw"), raw.get("pitch")
    if not (_finite(yaw) and _finite(pitch) and abs(float(pitch)) <= RIGHT_ANGLE):
        raise CloudError("The start view's yaw and pitch must be numbers of degrees, the pitch "
                         f"between -{RIGHT_ANGLE} and {RIGHT_ANGLE}.")
    return {"position": [float(value) for value in position], "yaw": float(yaw),
            "pitch": float(pitch)}


def check_layout(text: str, wc: WebsiteConfig) -> dict[str, Any] | None:
    """A game Layout from the owner's JSON text, or None for an empty box. See
    docs/pumpkin-smash.md for its fields; the viewer checks the round settings again."""
    if not text.strip():
        return None
    if len(text.encode("utf-8")) > wc.showcase_layout_max_bytes:
        raise CloudError(f"The game layout must be at most {wc.showcase_layout_max_bytes} bytes.")
    try:
        data = json.loads(text)
    except ValueError as error:
        raise CloudError(f"The game layout isn't JSON: {error}.") from None
    if not isinstance(data, dict):
        raise CloudError("The game layout must be a JSON object.")
    unknown = sorted(set(data) - LAYOUT_KEYS)
    if unknown:
        raise CloudError(f"The game layout has a field it doesn't know: {unknown[0]}. Its fields "
                         f"are {', '.join(sorted(LAYOUT_KEYS))}.")
    _check_spots(data.get("pumpkins"), "pumpkins", wc, normal=True, needed=True)
    _check_spots(data.get("bowls", []), "bowls", wc, normal=False, needed=False)
    if "wisp" in data and not _point(data["wisp"]):
        raise CloudError("The game layout's wisp must be a point of 3 numbers.")
    bounds = data.get("bounds")
    if bounds is not None and not _box(bounds):
        raise CloudError("The game layout's bounds must have a min and a max point, the min no "
                         "bigger than the max on each axis.")
    blocks = data.get("blocks", [])
    if not (isinstance(blocks, list) and len(blocks) <= wc.showcase_layout_max_spots
            and all(_box(block) for block in blocks)):
        raise CloudError(f"The game layout's blocks must be a list of at most "
                         f"{wc.showcase_layout_max_spots} boxes, each a min and a max point.")
    floor = data.get("floor")
    if floor is not None and not (isinstance(floor, dict) and _point(floor.get("point"))
                                  and _point(floor.get("normal")) and floor["normal"][1] > 0):
        raise CloudError("The game layout's floor must have a point and a normal, each 3 numbers, "
                         "the normal pointing up.")
    if "radius" in data and not (_finite(data["radius"]) and data["radius"] > 0):
        raise CloudError("The game layout's radius must be a number above 0.")
    if "start" in data:
        try:
            check_view(data["start"])
        except CloudError:
            raise CloudError("The game layout's start must have a position of 3 numbers, a yaw and "
                             f"a pitch, the pitch between -{RIGHT_ANGLE} and {RIGHT_ANGLE}.") from None
    rounds = data.get("rounds")
    if rounds is not None and not (isinstance(rounds, list) and len(rounds) <= wc.showcase_layout_max_spots
                                   and all(isinstance(r, dict) and all(_round_value(k, v) for k, v in r.items())
                                           for r in rounds)):
        raise CloudError("The game layout's rounds must be a list of objects of numbers, true or "
                         f"false, and a name of at most {ROUND_NAME_CHARS} characters.")
    return data


def _box(value: object) -> bool:
    return (isinstance(value, dict) and _point(value.get("min")) and _point(value.get("max"))
            and all(a <= b for a, b in zip(value["min"], value["max"])))


def _round_value(key: str, value: object) -> bool:
    if key == "name":
        return (isinstance(value, str) and 0 < len(value.strip()) <= ROUND_NAME_CHARS
                and not _has_control(value))
    return isinstance(value, bool) or _finite(value)


def _check_spots(spots: object, name: str, wc: WebsiteConfig, *, normal: bool,
                 needed: bool) -> None:
    most = wc.showcase_layout_max_spots
    if not isinstance(spots, list) or len(spots) > most or (needed and not spots):
        raise CloudError(f"The game layout's {name} must be a list of {1 if needed else 0} to "
                         f"{most} spots.")
    for spot in spots:
        if not (isinstance(spot, dict) and _point(spot.get("position"))
                and (not normal or _point(spot.get("normal")))):
            words = "a position and a normal" if normal else "a position"
            raise CloudError(f"Each of the game layout's {name} needs {words}, each 3 numbers.")


def _point(value: object) -> bool:
    return (isinstance(value, list) and len(value) == len(XYZ)
            and all(_finite(item) for item in value))


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _in_range(value: object, low: int, high: int, what: str, unit: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise CloudError(f"{what} must be a whole number of {unit} from {low} to {high}.")
    return value


def check_stop(raw: object, wc: WebsiteConfig) -> dict[str, Any]:
    """A tour stop from the owner's viewer: a name of 1 to `showcase_stop_name_chars` characters
    with no control characters, and the camera's view as check_view takes it."""
    most = wc.showcase_stop_name_chars
    name = raw.get("name") if isinstance(raw, Mapping) else None
    if not isinstance(name, str) or not 0 < len(name.strip()) <= most or _has_control(name):
        raise CloudError(f"Give the stop a name of 1 to {most} characters, like By the window.")
    try:
        view = check_view(raw.get("view"))
    except CloudError:
        raise CloudError("The stop's view must have a position of 3 numbers, a yaw and a pitch, "
                         f"the pitch between -{RIGHT_ANGLE} and {RIGHT_ANGLE}.") from None
    return {"name": name.strip(), "view": view}


def stops_text(stops: Sequence[Mapping[str, Any]]) -> str:
    return json.dumps([{"name": stop["name"], "view": dict(stop["view"])} for stop in stops],
                      separators=(",", ":"), sort_keys=True)


def add_stop(aws: Aws, entry: ShowcaseEntry, raw: object, wc: WebsiteConfig) -> dict[str, Any]:
    """Add the owner's named view as the entry's last tour stop."""
    if len(entry.tour_stops) >= wc.showcase_max_stops:
        raise CloudError(f"An entry can have at most {wc.showcase_max_stops} tour stops. Remove "
                         "one in the showcase manager first.")
    stop = check_stop(raw, wc)
    update_entry(aws, entry.job_id, {"tour_stops": stops_text([*entry.tour_stops, stop])})
    return stop


def changed_stops(stops: Sequence[Mapping[str, Any]], index: int | None,
                  action: str) -> list[dict[str, Any]]:
    """The stops after the manager's Up, Down or Remove on the stop at `index`. Up on the first
    stop and Down on the last leave the order as it is."""
    if action not in STOP_ACTIONS:
        raise CloudError("A tour stop can only move up, move down or be removed.")
    if index is None or not 0 <= index < len(stops):
        raise CloudError("That tour stop isn't on this entry any more. Reload the page.")
    changed = [dict(stop) for stop in stops]
    if action == "remove":
        del changed[index]
        return changed
    other = index - 1 if action == "up" else index + 1
    if 0 <= other < len(changed):
        changed[index], changed[other] = changed[other], changed[index]
    return changed


def change_stop(aws: Aws, entry: ShowcaseEntry, index: int | None, action: str) -> None:
    stops = changed_stops(entry.tour_stops, index, action)
    update_entry(aws, entry.job_id, {"tour_stops": stops_text(stops) if stops else None})


def check_order(value: object, wc: WebsiteConfig) -> int:
    return _in_range(value, 0, wc.showcase_max_order, "The place in the order", "places")


def update_entry(aws: Aws, job_id: str, changes: Mapping[str, Scalar | None]) -> None:
    """Change an entry that's there; a None value removes that field. A missing entry is a
    CloudError."""
    updates = tuple(Remove(name) if value is None else Set(name, value)
                    for name, value in changes.items())
    try:
        aws.table_update(entry_key(job_id), updates, ITEM_THERE)
    except ConditionFailed:
        raise CloudError(f"Job {job_id} isn't in the showcase. Add it first.") from None


def set_featured(aws: Aws, job_id: str) -> None:
    """Make this entry the featured one, taking the mark off any other."""
    for entry in list_entries(aws):
        if entry.featured and entry.job_id != job_id:
            update_entry(aws, entry.job_id, {"featured": False})
    update_entry(aws, job_id, {"featured": True})


def featured_entry(aws: Aws) -> ShowcaseEntry | None:
    return next((entry for entry in shown_entries(aws) if entry.featured), None)


def settings_text(settings: Mapping[str, Any]) -> str:
    return json.dumps(settings, separators=(",", ":"), sort_keys=True)


def remove_entry(aws: Aws, job_id: str) -> bool:
    key = entry_key(job_id)
    if aws.table_get(key) is None:
        return False
    aws.table_delete(key)
    return True


def public_splat(view: JobView, clean_sog: str, wc: WebsiteConfig) -> str | None:
    """The file in out/ that a shown entry's public page serves, or None when its Job can't be
    public: only a Job that finished with `clean_sog` can. `[website] showcase_sog`, a copy edited
    by hand after training, takes clean.sog's place when the Job has one. The Job's own page and
    download keep the pipeline's files."""
    if view.status not in DONE or view.result_file != clean_sog:
        return None
    return wc.showcase_sog if wc.showcase_sog in view.out_names else clean_sog


def licence_line(entry: ShowcaseEntry) -> str | None:
    if entry.licence == "cc-by":
        return f"Footage: {entry.credit}, CC BY"
    if entry.licence == "cc-by-sa":
        return (f"Footage: {entry.credit}, CC BY-SA. This splat is shared under CC BY-SA 4.0.")
    return f"Footage: {entry.credit}" if entry.credit else None


def _has_control(text: str) -> bool:
    return any(unicodedata.category(ch) == "Cc" for ch in text)

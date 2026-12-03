"""Listings: a home for rent or for sale, made from one of the Account's own jobs, with its details,
its 3D tour, named rooms, and a way to reach whoever listed it, all behind one public link,
`/l/<listing id>`.

The table holds, under string keys:

- `listing` / `id#<listing id>`: the listing. `account` and `job_id`, `state` (live, paused or
  removed), `details` and `rooms` as JSON text, `start_view` as JSON text when it's set,
  `created_at` and `updated_at`, and the `views` and `enquiries` counts.
- `account#<name>` / `listing#<listing id>`: the Account's own list of its listings.
- `account#<name>` / `enquiry#<10-digit epoch seconds>#<8 hex>`: one enquiry to that Account, with
  the listing's ID, the visitor's words, `state` (new or done) and `expires_at`, so the table
  deletes it after `enquiry_keep_days`.
- `enquiry-limit` / `address#<SHA-256 of the address>#<UTC hour>` and
  `enquiry-limit` / `listing#<listing id>#<UTC day>`: the enquiry counters, also with `expires_at`.

The website never deletes a listing or an enquiry: removing a listing sets its state. Its role's one
DeleteItem is for the showcase manager's Remove. A listing ID is 10 characters from a 31-letter
alphabet, so about 8 x 10^14 IDs, and a missing, removed or unknown ID gets the same 404 as a page
that doesn't exist.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from app.errors import TOO_MANY, PublicRefusal, bad_request, not_found
from app.showcase import check_view
from cloud.errors import CloudError
from cloud.table import (ITEM_ABSENT, ITEM_THERE, Add, AtMost, ConditionFailed, Equals, Key,
                         NotExists, Or, Prefix, Put, Remove, Set)

if TYPE_CHECKING:
    from app.config import WebsiteConfig
    from app.web import Deps

LISTING = "listing"
LIMIT = "enquiry-limit"
ID_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"
ID_LENGTH = 10
LISTING_ID = re.compile(f"[{ID_ALPHABET}]{{{ID_LENGTH}}}")
ENQUIRY_ID = re.compile(r"[0-9]{10}-[0-9a-f]{8}")
STATES = ("live", "paused", "removed")
_EPOCH_DIGITS = 10
_SUFFIX_BYTES = 4
_HOUR_SECONDS = 3600
_DAY_SECONDS = 24 * _HOUR_SECONDS
# A phone number has 8 to 15 digits (ITU-T E.164 allows at most 15). A 10-digit number with no
# country code counts as Indian, as brokers there write it.
_PHONE_DIGITS = (8, 15)
_LOCAL_DIGITS = 10
_LOCAL_CODE = "91"
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

KINDS = {"rent": "For rent", "sale": "For sale"}
PROPERTY_TYPES = {"apartment": "Apartment", "builder_floor": "Builder floor",
                  "house": "Independent house", "villa": "Villa", "studio": "Studio",
                  "pg": "PG or co-living"}
FURNISHING = {"unfurnished": "Unfurnished", "semi": "Semi-furnished", "full": "Fully furnished"}
TENANTS = {"any": "Anyone", "family": "Families", "bachelors": "Bachelors",
           "company": "Company lease"}
AMENITIES = {"lift": "Lift", "parking": "Car parking", "power_backup": "Power backup",
             "security": "24x7 security", "cctv": "CCTV", "water": "24x7 water",
             "gas": "Piped gas", "gym": "Gym", "pool": "Swimming pool", "clubhouse": "Clubhouse",
             "garden": "Garden or park", "play_area": "Children's play area", "wifi": "Wi-Fi ready",
             "ac": "Air conditioning", "pets": "Pets allowed", "gated": "Gated society"}


class ListingError(CloudError):
    """A detail that doesn't fit, with a message for the person filling the form."""


@dataclass(frozen=True)
class Details:
    """A listing's details, checked. Money is whole rupees and the area is square feet."""

    title: str
    kind: str
    property_type: str
    price: int
    deposit: int | None
    maintenance: int | None
    bedrooms: int
    bathrooms: int
    balconies: int | None
    area_sqft: int
    furnishing: str
    floor: int | None
    total_floors: int | None
    available_from: str | None          # YYYY-MM-DD
    tenants: str | None                  # for rent only
    locality: str
    city: str
    address: str | None
    description: str
    amenities: tuple[str, ...]
    contact_name: str
    contact_phone: str | None            # + and digits
    contact_email: str | None
    show_phone: bool
    whatsapp: bool


@dataclass(frozen=True)
class Room:
    name: str
    view: Mapping[str, Any]


@dataclass(frozen=True)
class Listing:
    listing_id: str
    account: str
    job_id: str
    state: str
    details: Details
    rooms: tuple[Room, ...] = ()
    start_view: Mapping[str, Any] | None = None
    created_at: int = 0
    updated_at: int = 0
    views: int = 0
    enquiries: int = 0


@dataclass(frozen=True)
class Enquiry:
    enquiry_id: str                      # <epoch seconds>-<8 hex>
    listing_id: str
    name: str
    phone: str | None
    email: str | None
    message: str
    visit: bool
    visit_time: str | None
    state: str = "new"
    created_at: int = 0


def listing_key(listing_id: str) -> Key:
    return Key(LISTING, f"id#{listing_id}")


def index_key(account: str, listing_id: str) -> Key:
    return Key(f"account#{account}", f"listing#{listing_id}")


def enquiry_key(account: str, enquiry_id: str) -> Key:
    seconds, _, suffix = enquiry_id.partition("-")
    return Key(f"account#{account}", f"enquiry#{seconds}#{suffix}")


def well_formed_id(value: str) -> bool:
    return LISTING_ID.fullmatch(value) is not None


def new_listing_id(deps: Deps) -> str:
    return "".join(deps.random.choice(ID_ALPHABET) for _ in range(ID_LENGTH))


# Checking a form

def check_details(fields: Mapping[str, str], wc: WebsiteConfig) -> Details:
    """The details from the listing form's fields, or a ListingError that names the field."""
    kind = _choice(fields, "kind", KINDS, "Rent or sale")
    rent = kind == "rent"
    property_type = _choice(fields, "property_type", PROPERTY_TYPES, "The kind of home")
    bedrooms = _whole(fields, "bedrooms", 0, wc.listing_max_count, "Bedrooms", needed=True)
    floor = _whole(fields, "floor", 0, wc.listing_max_floor, "The floor")
    total = _whole(fields, "total_floors", 1, wc.listing_max_floor, "The floors in the building")
    if floor is not None and total is not None and floor > total:
        raise ListingError("The floor can't be higher than the floors in the building.")
    locality = _text(fields, "locality", wc.listing_max_text_chars, "The locality", needed=True)
    details = Details(
        title="", kind=kind, property_type=property_type,
        price=_money(fields, "price", wc, "The rent" if rent else "The price", needed=True),
        deposit=_money(fields, "deposit", wc, "The deposit") if rent else None,
        maintenance=_money(fields, "maintenance", wc, "The maintenance"),
        bedrooms=bedrooms,
        bathrooms=_whole(fields, "bathrooms", 0, wc.listing_max_count, "Bathrooms", needed=True),
        balconies=_whole(fields, "balconies", 0, wc.listing_max_count, "Balconies"),
        area_sqft=_whole(fields, "area_sqft", 1, wc.listing_max_area_sqft, "The area", needed=True),
        furnishing=_choice(fields, "furnishing", FURNISHING, "Furnishing"),
        floor=floor, total_floors=total, available_from=_date(fields),
        tenants=_choice(fields, "tenants", TENANTS, "Preferred tenants") if rent else None,
        locality=locality,
        city=_text(fields, "city", wc.listing_max_text_chars, "The city", needed=True),
        address=_text(fields, "address", wc.listing_max_text_chars, "The address") or None,
        description=_text(fields, "description", wc.listing_max_description_chars,
                          "The description", lines=True) or "",
        amenities=tuple(key for key in AMENITIES if f"amenity-{key}" in fields),
        contact_name=_text(fields, "contact_name", wc.listing_max_text_chars, "Your name",
                           needed=True),
        contact_phone=phone_number(fields.get("contact_phone", ""), "Your phone number"),
        contact_email=_email(fields.get("contact_email", ""), wc, "Your email"),
        show_phone="show_phone" in fields, whatsapp="whatsapp" in fields)
    if (details.show_phone or details.whatsapp) and details.contact_phone is None:
        raise ListingError("Add your phone number to show it or to take WhatsApp messages, or "
                           "turn those off.")
    title = _text(fields, "title", wc.max_title_chars, "The title") or default_title(details)
    return replace(details, title=title[:wc.max_title_chars])


def default_title(details: Details) -> str:
    """Like "2 BHK apartment for rent in Indiranagar"."""
    kind = "for rent" if details.kind == "rent" else "for sale"
    return f"{layout_label(details)} {PROPERTY_TYPES[details.property_type].lower()} {kind} in " \
           f"{details.locality}"


def layout_label(details: Details) -> str:
    if details.bedrooms == 0:
        return "1 RK"
    return f"{details.bedrooms} BHK"


def phone_number(raw: str, what: str) -> str | None:
    """A phone number as + and its digits, or None for an empty field."""
    text = raw.strip()
    if not text:
        return None
    if re.fullmatch(r"\+?[0-9 ()-]+", text) is None:
        raise ListingError(f"{what} can have only digits, spaces, dashes and a leading +.")
    digits = re.sub(r"[^0-9]", "", text)
    if not text.startswith("+"):
        if len(digits) == _LOCAL_DIGITS + 1 and digits.startswith("0"):
            digits = digits[1:]
        if len(digits) == _LOCAL_DIGITS:
            digits = _LOCAL_CODE + digits
    low, high = _PHONE_DIGITS
    if not low <= len(digits) <= high:
        raise ListingError(f"{what} needs {low} to {high} digits, with the country code, like "
                           "+91 98765 43210.")
    return "+" + digits


def shown_phone(phone: str) -> str:
    """A kept number as people write it: +91 98765 43210 for India, else + and its digits."""
    digits = phone.lstrip("+")
    if digits.startswith(_LOCAL_CODE) and len(digits) == len(_LOCAL_CODE) + _LOCAL_DIGITS:
        local = digits[len(_LOCAL_CODE):]
        return f"+{_LOCAL_CODE} {local[:5]} {local[5:]}"
    return phone


def check_enquiry(fields: Mapping[str, str], listing_id: str, wc: WebsiteConfig,
                  now: datetime, random_hex: str) -> Enquiry:
    """An enquiry from the listing page's form. It needs a name and a phone number or an email."""
    name = _text(fields, "name", wc.listing_max_text_chars, "Your name", needed=True)
    phone = phone_number(fields.get("phone", ""), "Your phone number")
    email = _email(fields.get("email", ""), wc, "Your email")
    if phone is None and email is None:
        raise ListingError("Add a phone number or an email, so they can reply.")
    message = _text(fields, "message", wc.enquiry_max_message_chars, "Your message", lines=True)
    seconds = int(now.timestamp())
    return Enquiry(enquiry_id=f"{seconds:0{_EPOCH_DIGITS}d}-{random_hex}", listing_id=listing_id,
                   name=name, phone=phone, email=email, message=message or "",
                   visit="visit" in fields,
                   visit_time=_text(fields, "visit_time", wc.listing_max_text_chars,
                                    "When you'd like to visit") or None,
                   created_at=seconds)


def _has_control(text: str, lines: bool) -> bool:
    allowed = "\n\r\t" if lines else ""
    return any(unicodedata.category(ch) == "Cc" and ch not in allowed for ch in text)


def _text(fields: Mapping[str, str], name: str, most: int, what: str, *, needed: bool = False,
          lines: bool = False) -> str:
    text = fields.get(name, "").strip()
    if lines:
        text = text.replace("\r\n", "\n")
    if needed and not text:
        raise ListingError(f"{what} is missing.")
    if len(text) > most:
        raise ListingError(f"{what} can be at most {most} characters.")
    if _has_control(text, lines):
        raise ListingError(f"{what} has a character that can't be shown.")
    return text


def _whole(fields: Mapping[str, str], name: str, low: int, high: int, what: str, *,
           needed: bool = False) -> int | None:
    text = fields.get(name, "").strip().replace(",", "").replace(" ", "")
    if not text:
        if needed:
            raise ListingError(f"{what} is missing.")
        return None
    if not text.isdigit() or not text.isascii():
        raise ListingError(f"{what} must be a whole number.")
    value = int(text)
    if not low <= value <= high:
        raise ListingError(f"{what} must be from {low:,} to {high:,}.")
    return value


def _money(fields: Mapping[str, str], name: str, wc: WebsiteConfig, what: str, *,
           needed: bool = False) -> int | None:
    cleaned = {name: fields.get(name, "").replace("₹", "").replace("Rs", "").replace("rs", "")}
    return _whole(cleaned, name, 1 if needed else 0, wc.listing_max_price, f"{what} in rupees",
                  needed=needed)


def _choice(fields: Mapping[str, str], name: str, options: Mapping[str, str], what: str) -> str:
    value = fields.get(name, "")
    if value not in options:
        raise ListingError(f"{what}: pick one of the choices.")
    return value


def _date(fields: Mapping[str, str]) -> str | None:
    text = fields.get("available_from", "").strip()
    if not text:
        return None
    try:
        if _DATE.fullmatch(text) is None:
            raise ValueError(text)
        date.fromisoformat(text)
    except ValueError:
        raise ListingError("The date it's free from must be a real date.") from None
    return text


def _email(raw: str, wc: WebsiteConfig, what: str) -> str | None:
    text = raw.strip()
    if not text:
        return None
    if len(text) > wc.listing_max_text_chars or _EMAIL.fullmatch(text) is None:
        raise ListingError(f"{what} doesn't look like an email address.")
    return text


# Reading and writing listings

def details_text(details: Details) -> str:
    data = asdict(details)
    data["amenities"] = list(details.amenities)
    return json.dumps(data, separators=(",", ":"), sort_keys=True)


def details_from(data: Mapping[str, Any]) -> Details:
    """Details from their stored JSON, which only check_details ever wrote."""
    values = {name: data.get(name) for name in Details.__dataclass_fields__}
    values["amenities"] = tuple(a for a in data.get("amenities") or () if a in AMENITIES)
    values["show_phone"] = data.get("show_phone") is True
    values["whatsapp"] = data.get("whatsapp") is True
    for name in ("title", "description", "locality", "city", "contact_name"):
        values[name] = str(values[name] or "")
    for name in ("price", "bedrooms", "bathrooms", "area_sqft"):
        values[name] = _stored_int(values[name])
    return Details(**values)


def _stored_int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _json(value: object) -> Any:
    if not isinstance(value, str):
        return None
    try:
        return json.loads(value)
    except ValueError:
        return None


def read_listing(item: Mapping[str, Any]) -> Listing:
    rooms = _json(item.get("rooms")) or []
    stored = _json(item.get("details"))
    return Listing(listing_id=str(item["sk"])[len("id#"):], account=str(item.get("account", "")),
                   job_id=str(item.get("job_id", "")), state=str(item.get("state", "removed")),
                   details=details_from(stored if isinstance(stored, dict) else {}),
                   rooms=tuple(Room(name=str(r.get("name", "")), view=r["view"])
                               for r in rooms if isinstance(r, dict) and isinstance(r.get("view"), dict)),
                   start_view=_json(item.get("start_view")),
                   created_at=_stored_int(item.get("created_at")),
                   updated_at=_stored_int(item.get("updated_at")),
                   views=_stored_int(item.get("views")),
                   enquiries=_stored_int(item.get("enquiries")))


def create(deps: Deps, account: str, job_id: str, details: Details, now: datetime) -> Listing:
    """A new live listing of the Account's own job. The handler has checked the job is theirs."""
    wc = deps.website
    if len(deps.aws.table_query(f"account#{account}", Prefix("listing#"))) >= wc.listing_max_per_account:
        raise bad_request(f"An account can have at most {wc.listing_max_per_account} listings.")
    listing = Listing(listing_id=new_listing_id(deps), account=account, job_id=job_id,
                      state="live", details=details, created_at=int(now.timestamp()),
                      updated_at=int(now.timestamp()))
    key, index = listing_key(listing.listing_id), index_key(account, listing.listing_id)
    item = {"pk": key.pk, "sk": key.sk, "account": account, "job_id": job_id, "state": "live",
            "details": details_text(details), "rooms": "[]", "created_at": listing.created_at,
            "updated_at": listing.updated_at, "views": 0, "enquiries": 0}
    try:
        deps.aws.table_transact([Put(item, ITEM_ABSENT),
                                 Put({"pk": index.pk, "sk": index.sk,
                                      "created_at": listing.created_at}, ITEM_ABSENT)])
    except ConditionFailed:
        raise bad_request("That didn't save because of a clash. Press Save again.") from None
    return listing


def find(deps: Deps, listing_id: str) -> Listing | None:
    """The listing, or None for a malformed, unknown or removed ID, with no read for a malformed."""
    if not well_formed_id(listing_id):
        return None
    item = deps.aws.table_get(listing_key(listing_id))
    if item is None or item.get("state") not in ("live", "paused"):
        return None
    return read_listing(item)


def owned(deps: Deps, account: str, listing_id: str) -> Listing:
    """The Account's own listing, or the 404."""
    listing = find(deps, listing_id)
    if listing is None or listing.account != account:
        raise not_found()
    return listing


def list_owned(deps: Deps, account: str) -> list[Listing]:
    """The Account's listings that aren't removed, newest first."""
    index = deps.aws.table_query(f"account#{account}", Prefix("listing#"))
    ids = [str(item["sk"])[len("listing#"):] for item in index]
    items = deps.aws.table_get_many([listing_key(listing_id) for listing_id in ids]) if ids else []
    found = [read_listing(item) for item in items
             if item is not None and item.get("state") in ("live", "paused")
             and item.get("account") == account]
    return sorted(found, key=lambda listing: (listing.created_at, listing.listing_id), reverse=True)


def _update(deps: Deps, listing: Listing, updates: Sequence[Set | Remove | Add],
            now: datetime) -> None:
    try:
        deps.aws.table_update(listing_key(listing.listing_id),
                              (*updates, Set("updated_at", int(now.timestamp()))),
                              Equals("account", listing.account))
    except ConditionFailed:
        raise not_found() from None


def save_details(deps: Deps, listing: Listing, details: Details, now: datetime) -> None:
    _update(deps, listing, (Set("details", details_text(details)),), now)


def set_state(deps: Deps, listing: Listing, state: str, now: datetime) -> None:
    if state not in STATES:
        raise bad_request("That isn't a state a listing can have.")
    _update(deps, listing, (Set("state", state),), now)


def rooms_text(rooms: Sequence[Room]) -> str:
    return json.dumps([{"name": room.name, "view": dict(room.view)} for room in rooms],
                      separators=(",", ":"), sort_keys=True)


def add_room(deps: Deps, listing: Listing, raw: Mapping[str, Any], now: datetime) -> Room:
    """A named room from the owner's viewer: where the camera was and what they called it."""
    wc = deps.website
    if len(listing.rooms) >= wc.listing_max_rooms:
        raise bad_request(f"A tour can have at most {wc.listing_max_rooms} rooms. Remove one first.")
    name = raw.get("name")
    if not isinstance(name, str):
        raise bad_request("Give the room a name, like Kitchen.")
    try:
        room = Room(name=_text({"name": name}, "name", wc.listing_max_text_chars, "The room's name",
                               needed=True),
                    view=check_view(raw.get("view")))
    except CloudError as error:
        raise bad_request(str(error)) from None
    _update(deps, listing, (Set("rooms", rooms_text((*listing.rooms, room))),), now)
    return room


def remove_room(deps: Deps, listing: Listing, index: int | None, now: datetime) -> None:
    if index is None or not 0 <= index < len(listing.rooms):
        raise bad_request("That room isn't on this tour any more. Reload the page.")
    rooms = [room for n, room in enumerate(listing.rooms) if n != index]
    _update(deps, listing, (Set("rooms", rooms_text(rooms)),), now)


def set_start_view(deps: Deps, listing: Listing, raw: object, now: datetime) -> None:
    try:
        view = check_view(raw)
    except CloudError as error:
        raise bad_request(str(error)) from None
    _update(deps, listing, (Set("start_view", json.dumps(view, sort_keys=True)),), now)


def clear_start_view(deps: Deps, listing: Listing, now: datetime) -> None:
    _update(deps, listing, (Remove("start_view"),), now)


def count_view(deps: Deps, listing: Listing) -> None:
    """One more view of a live listing. A failed count never stops the page."""
    try:
        deps.aws.table_update(listing_key(listing.listing_id), (Add("views", 1),),
                              Equals("state", "live"))
    except (ConditionFailed, CloudError):
        pass


def viewer_settings(listing: Listing, wc: WebsiteConfig) -> dict[str, Any]:
    """The viewer's settings for a listing: the tour, which walks the listing's named rooms in
    order, the owner's start view, and none of the showcase's Halloween extras."""
    return {"fov": wc.showcase_fov_default, "start_view": listing.start_view, "fullscreen": False,
            "tour": True, "haunted": False, "ghosts": False, "move_speed": 100, "smash": False,
            "tour_stops": [{"name": room.name, "view": dict(room.view)} for room in listing.rooms]}


# Enquiries

def record_enquiry(deps: Deps, listing: Listing, enquiry: Enquiry, address: str,
                   now: datetime) -> None:
    """Keep the enquiry for the listing's owner, within the address's and the listing's limits."""
    wc = deps.website
    seconds = int(now.timestamp())
    hour, day = seconds // _HOUR_SECONDS, now.astimezone(timezone.utc).date().isoformat()
    digest = hashlib.sha256(address.encode("utf-8", "replace")).hexdigest()
    _take(deps, Key(LIMIT, f"address#{digest}#{hour}"), wc.enquiry_per_address_hour,
          (hour + 1) * _HOUR_SECONDS, "You've sent a lot of messages from here. Try again in an hour.")
    _take(deps, Key(LIMIT, f"listing#{listing.listing_id}#{day}"), wc.enquiry_per_listing_day,
          seconds + _DAY_SECONDS, "This listing has had a lot of messages today. Try again tomorrow, "
                                  "or use the call or WhatsApp button.")
    key = enquiry_key(listing.account, enquiry.enquiry_id)
    item: dict[str, Any] = {"pk": key.pk, "sk": key.sk, "listing_id": listing.listing_id,
                            "name": enquiry.name, "message": enquiry.message,
                            "visit": enquiry.visit, "state": "new", "created_at": seconds,
                            "expires_at": int((now + timedelta(days=wc.enquiry_keep_days)).timestamp())}
    for name in ("phone", "email", "visit_time"):
        value = getattr(enquiry, name)
        if value:
            item[name] = value
    try:
        deps.aws.table_put(item, ITEM_ABSENT)
    except ConditionFailed:
        raise bad_request("That message clashed with another. Send it again.") from None
    try:
        deps.aws.table_update(listing_key(listing.listing_id), (Add("enquiries", 1),), ITEM_THERE)
    except ConditionFailed:
        pass


def _take(deps: Deps, key: Key, limit: int, expires_at: int, message: str) -> None:
    try:
        deps.aws.table_update(key, (Add("count", 1), Set("expires_at", expires_at)),
                              Or((NotExists("count"), AtMost("count", limit - 1))))
    except ConditionFailed:
        raise PublicRefusal(TOO_MANY, "too_many", message) from None


def read_enquiry(item: Mapping[str, Any]) -> Enquiry:
    _, seconds, suffix = str(item["sk"]).split("#", 2)
    return Enquiry(enquiry_id=f"{seconds}-{suffix}", listing_id=str(item.get("listing_id", "")),
                   name=str(item.get("name", "")), phone=_optional(item.get("phone")),
                   email=_optional(item.get("email")), message=str(item.get("message", "")),
                   visit=item.get("visit") is True, visit_time=_optional(item.get("visit_time")),
                   state=str(item.get("state", "new")), created_at=_stored_int(item.get("created_at")))


def _optional(value: object) -> str | None:
    return str(value) if isinstance(value, str) and value else None


def list_enquiries(deps: Deps, account: str, now: datetime) -> list[Enquiry]:
    """The Account's enquiries still kept, newest first. The table's TTL can run late, so the
    expiry is checked here too."""
    items = deps.aws.table_query(f"account#{account}", Prefix("enquiry#"))
    kept = [item for item in items if _stored_int(item.get("expires_at")) > now.timestamp()]
    return [read_enquiry(item) for item in reversed(kept)]


def mark_enquiry(deps: Deps, account: str, enquiry_id: str, state: str) -> None:
    if ENQUIRY_ID.fullmatch(enquiry_id) is None or state not in ("new", "done"):
        raise not_found()
    try:
        deps.aws.table_update(enquiry_key(account, enquiry_id), (Set("state", state),), ITEM_THERE)
    except ConditionFailed:
        raise not_found() from None


# Money in Indian digit grouping

def rupees(value: int) -> str:
    """Like ₹1,25,000: the last three digits, then pairs."""
    digits = str(value)
    head, tail = digits[:-3], digits[-3:]
    pairs = []
    while head:
        pairs.insert(0, head[-2:])
        head = head[:-2]
    return "₹" + ",".join([*pairs, tail]) if pairs else "₹" + tail


def rupees_short(value: int) -> str:
    """Like ₹1.25 Cr or ₹85 L for a sale price, and the full figure below a lakh."""
    crore, lakh = 10_000_000, 100_000
    if value >= crore:
        return f"₹{_trim(value / crore)} Cr"
    if value >= lakh:
        return f"₹{_trim(value / lakh)} L"
    return rupees(value)


def _trim(number: float) -> str:
    return f"{number:.2f}".rstrip("0").rstrip(".")


def free_from(details: Details, today: date) -> str:
    """When the home is free: "Now", or a date like 1 Jan 2027."""
    if details.available_from is None:
        return "Now"
    when = date.fromisoformat(details.available_from)
    return "Now" if when <= today else f"{when.day} {when:%b %Y}"

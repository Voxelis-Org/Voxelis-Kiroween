"""Listings, app/listings.py and their routes: the details form's checks, rupees in Indian digit
grouping, phone numbers, making a listing from one's own tour, its public page with the 3D tour and
the rooms, enquiries and their limits, pausing and removing, and that nobody else can change one."""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app import listings, pages
from app.handler import handle
from app.listings import ListingError, check_details, phone_number, rupees, rupees_short
from tests.website_helpers import (JOB_ID, T0, event, seed_job, sign_in_as, website,
                                   website_config)

HOST = "abc123.lambda-url.us-east-1.on.aws"
SAME = {"origin": f"https://{HOST}", "sec-fetch-site": "same-origin"}
FORM = {"kind": "rent", "property_type": "apartment", "furnishing": "semi", "price": "35,000",
        "deposit": "100000", "maintenance": "2500", "bedrooms": "2", "bathrooms": "2",
        "balconies": "1", "area_sqft": "1150", "floor": "4", "total_floors": "12",
        "locality": "Indiranagar", "city": "Bengaluru", "tenants": "family",
        "available_from": "2027-01-01", "description": "Sunny.\nNear the metro.",
        "contact_name": "Asha", "contact_phone": "98765 43210", "whatsapp": "on",
        "amenity-lift": "on", "amenity-gym": "on"}


def call(deps, method: str, path: str, **kwargs) -> dict:
    return handle(event(method, path, **kwargs), deps, deps.clock())


# The details form

def test_a_full_form_gives_the_details_and_a_title_when_none_is_given() -> None:
    details = check_details(FORM, website_config())
    assert details.title == "2 BHK apartment for rent in Indiranagar"
    assert (details.price, details.deposit, details.maintenance) == (35000, 100000, 2500)
    assert (details.bedrooms, details.bathrooms, details.area_sqft) == (2, 2, 1150)
    assert details.contact_phone == "+919876543210" and details.whatsapp and not details.show_phone
    assert details.amenities == ("lift", "gym") and details.available_from == "2027-01-01"
    assert check_details({**FORM, "title": "  Corner flat  "}, website_config()).title == "Corner flat"
    studio = check_details({**FORM, "bedrooms": "0"}, website_config())
    assert studio.title.startswith("1 RK apartment")


def test_a_sale_has_no_deposit_and_no_preferred_tenants() -> None:
    sale = check_details({**FORM, "kind": "sale", "price": "12500000"}, website_config())
    assert sale.deposit is None and sale.tenants is None and "for sale" in sale.title
    assert pages.price_line(sale) == "₹1.25 Cr"


@pytest.mark.parametrize(("change", "words"), [
    ({"price": ""}, "The rent in rupees is missing"),
    ({"kind": "sale", "price": "0"}, "The price in rupees must be from 1"),
    ({"price": "35k"}, "whole number"),
    ({"bedrooms": "99"}, "Bedrooms must be from 0 to 20"),
    ({"floor": "13"}, "can't be higher than the floors"),
    ({"locality": " "}, "The locality is missing"),
    ({"kind": "lease"}, "Rent or sale"),
    ({"furnishing": "posh"}, "Furnishing"),
    ({"available_from": "2027-02-30"}, "real date"),
    ({"contact_phone": "", "show_phone": "on"}, "Add your phone number"),
    ({"contact_phone": "call me"}, "only digits"),
    ({"contact_phone": "12345"}, "8 to 15 digits"),
    ({"contact_email": "asha@"}, "doesn't look like an email"),
    ({"description": "x" * 2001}, "at most 2000 characters"),
    ({"contact_name": "Asha\x07"}, "can't be shown"),
])
def test_a_detail_that_doesnt_fit_is_refused_by_name(change: dict, words: str) -> None:
    with pytest.raises(ListingError, match=re.escape(words)):
        check_details({**FORM, **change}, website_config())


@pytest.mark.parametrize(("raw", "kept"), [("9876543210", "+919876543210"),
                                           ("098765 43210", "+919876543210"),
                                           ("+44 20 7946 0958", "+442079460958"),
                                           ("(+1) 415-555-0100", None), ("", None)])
def test_phone_numbers_keep_plus_and_digits(raw: str, kept: str | None) -> None:
    if raw.startswith("("):
        with pytest.raises(ListingError):
            phone_number(raw, "Phone")
        return
    assert phone_number(raw, "Phone") == kept
    if kept and kept.startswith("+91"):
        assert listings.shown_phone(kept) == "+91 98765 43210"


@pytest.mark.parametrize(("value", "text"), [(0, "₹0"), (999, "₹999"), (1000, "₹1,000"),
                                             (35000, "₹35,000"), (150000, "₹1,50,000"),
                                             (12345678, "₹1,23,45,678"),
                                             (10000000000, "₹10,00,00,00,000")])
def test_rupees_use_indian_digit_grouping(value: int, text: str) -> None:
    assert rupees(value) == text


def test_sale_prices_shorten_to_lakhs_and_crores() -> None:
    assert [rupees_short(v) for v in (85000, 8500000, 10000000, 12500000)] == [
        "₹85,000", "₹85 L", "₹1 Cr", "₹1.25 Cr"]


@given(st.integers(min_value=0, max_value=10**12))
def test_property_rupees_keep_every_digit_in_indian_groups(value: int) -> None:
    text = rupees(value)
    assert text.replace("₹", "").replace(",", "") == str(value)
    assert re.fullmatch(r"₹(\d{1,2}(,\d{2})*,)?\d{1,3}", text)


_TEXT = st.text(min_size=0, max_size=40)


@settings(max_examples=150, deadline=None)
@given(locality=_TEXT, city=_TEXT, name=_TEXT, description=st.text(max_size=200),
       price=st.integers(min_value=-5, max_value=10**11), bedrooms=st.integers(-2, 30))
def test_property_accepted_details_are_clean_and_round_trip(locality, city, name, description,
                                                            price, bedrooms) -> None:
    wc = website_config()
    fields = {**FORM, "locality": locality, "city": city, "contact_name": name,
              "description": description, "price": str(price), "bedrooms": str(bedrooms)}
    try:
        details = check_details(fields, wc)
    except ListingError:
        return
    assert 1 <= details.price <= wc.listing_max_price and 0 <= details.bedrooms <= wc.listing_max_count
    for text in (details.locality, details.city, details.contact_name, details.title):
        assert text and text == text.strip() and not any(ord(ch) < 32 for ch in text)
    assert listings.details_from(json.loads(listings.details_text(details))) == details


# Through the website

@pytest.fixture
def deps(tmp_path: Path):
    deps = website(tmp_path)
    seed_job(deps)
    return deps


def make_listing(deps, cookies, csrf, **change) -> str:
    body = urlencode({"csrf": csrf, "job_id": JOB_ID, **FORM, **change})
    made = call(deps, "POST", "/listings", cookies=cookies, body=body, headers=SAME)
    assert made["statusCode"] == 303, made.get("body", "")[:500]
    return made["headers"]["Location"].split("/")[2].split("?")[0]


def test_an_owner_makes_a_listing_from_their_own_tour(deps) -> None:
    cookies, csrf = sign_in_as(deps, "judges")
    new = call(deps, "GET", "/listings/new", cookies=cookies, query=f"job={JOB_ID}")
    assert new["statusCode"] == 200 and f'<option value="{JOB_ID}" selected>' in new["body"]
    listing_id = make_listing(deps, cookies, csrf)
    assert listings.well_formed_id(listing_id)
    item = deps.aws.items[("listing", f"id#{listing_id}")]
    assert item["account"] == "judges" and item["job_id"] == JOB_ID and item["state"] == "live"
    assert ("account#judges", f"listing#{listing_id}") in deps.aws.items
    manage = call(deps, "GET", f"/listings/{listing_id}", cookies=cookies, query="made=1")
    assert "Your listing is live." in manage["body"]
    assert f'value="https://{HOST}/l/{listing_id}"' in manage["body"]
    assert f'data-rooms-url="/api/listings/{listing_id}/rooms"' in manage["body"]
    dashboard = call(deps, "GET", "/listings", cookies=cookies)
    assert "2 BHK apartment for rent in Indiranagar" in dashboard["body"]
    assert "₹35,000 /month" in dashboard["body"] and "0 views" in dashboard["body"]
    behind = call(deps, "GET", "/listings", cookies=cookies,
                  headers={"x-forwarded-host": "splattr.voxelis.in"})
    assert f'value="https://splattr.voxelis.in/l/{listing_id}"' in behind["body"]


def test_a_listing_needs_ones_own_tour_and_a_bad_form_keeps_what_was_typed(deps) -> None:
    cookies, csrf = sign_in_as(deps, "judges")
    seed_job(deps, "20261201-130000-aaaaaa", account="other")
    before = dict(deps.aws.items)
    for job in ("20261201-130000-aaaaaa", "not-a-job"):
        body = urlencode({"csrf": csrf, "job_id": job, **FORM})
        answer = call(deps, "POST", "/listings", cookies=cookies, body=body, headers=SAME)
        assert answer["statusCode"] == 400 and "Pick one of your own scenes." in answer["body"]
    body = urlencode({"csrf": csrf, "job_id": JOB_ID, **FORM, "price": "", "locality": "Koramangala"})
    answer = call(deps, "POST", "/listings", cookies=cookies, body=body, headers=SAME)
    assert answer["statusCode"] == 400 and "The rent in rupees is missing." in answer["body"]
    assert 'value="Koramangala"' in answer["body"]
    assert deps.aws.items == before


def test_the_public_page_shows_the_tour_the_details_and_the_contact_buttons(deps) -> None:
    cookies, csrf = sign_in_as(deps, "judges")
    listing_id = make_listing(deps, cookies, csrf, show_phone="on")
    page = call(deps, "GET", f"/l/{listing_id}")
    html = page["body"]
    assert page["statusCode"] == 200 and page["headers"]["X-Robots-Tag"] == "noindex, nofollow"
    assert "₹35,000 /month" in html and "Deposit ₹1,00,000" in html and "1,150" in html
    assert "Floor</dt><dd>4 of 12" in html and "Families" in html and "<li>Gym</li>" in html
    assert 'href="https://wa.me/919876543210?text=' in html and 'href="tel:+919876543210"' in html
    assert "Call +91 98765 43210" in html and 'class="phone-bar"' in html
    assert f'<script type="module" src="/l/{listing_id}/viewer/embed.js"></script>' in html
    settings_json = json.loads(re.search(r'data-settings="([^"]+)"', html).group(1)
                               .replace("&quot;", '"'))
    assert settings_json["smash"] is False and settings_json["ghosts"] is False
    assert "connect-src 'self' https://" in page["headers"]["Content-Security-Policy"]
    assert '<meta property="og:title" content="2 BHK apartment for rent in Indiranagar">' in html
    for absent in ("csrf", "/download", "Sign out", "data-rooms-url", "data-use-view-url"):
        assert absent not in html, absent
    assert deps.aws.items[("listing", f"id#{listing_id}")]["views"] == 1
    module = call(deps, "GET", f"/l/{listing_id}/viewer/embed.js")
    assert module["statusCode"] == 200 and module["headers"]["Cache-Control"].startswith("public")


def test_a_tour_still_running_shows_the_details_and_says_so(deps) -> None:
    cookies, csrf = sign_in_as(deps, "judges")
    seed_job(deps, "20261202-080000-bbbbbb", status=None, files=(), reports=("frames",))
    listing_id = make_listing(deps, cookies, csrf, job_id="20261202-080000-bbbbbb")
    html = call(deps, "GET", f"/l/{listing_id}")["body"]
    assert "still being made" in html and "data-splat-url" not in html and "₹35,000" in html
    assert "img-src 'self';" in call(deps, "GET", f"/l/{listing_id}")["headers"][
        "Content-Security-Policy"]


def test_a_visitor_sends_an_enquiry_and_the_owner_reads_it(deps) -> None:
    cookies, csrf = sign_in_as(deps, "judges")
    listing_id = make_listing(deps, cookies, csrf)
    body = urlencode({"name": "Ravi", "phone": "91234 56789", "message": "Still free?",
                      "visit": "on", "visit_time": "Saturday 10am", "website": ""})
    sent = call(deps, "POST", f"/l/{listing_id}/enquire", body=body, headers=SAME)
    assert sent["statusCode"] == 303
    assert sent["headers"]["Location"] == f"/l/{listing_id}?sent=1#contact"
    thanks = call(deps, "GET", f"/l/{listing_id}", query="sent=1")
    assert "Sent. They have your message" in thanks["body"]
    assert deps.aws.items[("listing", f"id#{listing_id}")]["views"] == 0   # not counted
    stored = [item for (pk, sk), item in deps.aws.items.items()
              if pk == "account#judges" and sk.startswith("enquiry#")]
    assert len(stored) == 1 and stored[0]["phone"] == "+919123456789"
    assert stored[0]["expires_at"] == int((T0 + timedelta(days=90)).timestamp())
    assert deps.aws.items[("listing", f"id#{listing_id}")]["enquiries"] == 1
    inbox = call(deps, "GET", "/enquiries", cookies=cookies)["body"]
    assert "Ravi" in inbox and "Still free?" in inbox and "Saturday 10am" in inbox
    assert 'href="tel:+919123456789"' in inbox and "Mark as handled" in inbox
    assert '<span class="badge">1 new</span>' in call(deps, "GET", "/listings", cookies=cookies)["body"]
    enquiry_id = stored[0]["sk"].split("#", 1)[1].replace("#", "-")
    done = call(deps, "POST", f"/enquiries/{enquiry_id}", cookies=cookies,
                body=f"csrf={csrf}&state=done", headers=SAME)
    assert done["statusCode"] == 303 and stored[0]["sk"] and \
        deps.aws.items[("account#judges", stored[0]["sk"])]["state"] == "done"
    assert "badge" not in call(deps, "GET", "/listings", cookies=cookies)["body"]
    deps.clock.advance(days=91)
    assert "Ravi" not in call(deps, "GET", "/enquiries", cookies=cookies)["body"]


def test_a_bad_enquiry_keeps_what_was_typed_and_a_robots_is_dropped(deps) -> None:
    cookies, csrf = sign_in_as(deps, "judges")
    listing_id = make_listing(deps, cookies, csrf)
    before = len(deps.aws.items)
    bad = call(deps, "POST", f"/l/{listing_id}/enquire", headers=SAME,
               body=urlencode({"name": "Ravi", "message": "Hello there"}))
    assert bad["statusCode"] == 400 and "Add a phone number or an email" in bad["body"]
    assert 'value="Ravi"' in bad["body"] and "Hello there" in bad["body"]
    robot = call(deps, "POST", f"/l/{listing_id}/enquire", headers=SAME,
                 body=urlencode({"name": "Bot", "phone": "9123456789", "website": "spam.example"}))
    assert robot["statusCode"] == 303 and len(deps.aws.items) == before
    elsewhere = call(deps, "POST", f"/l/{listing_id}/enquire",
                     headers={"origin": "https://evil.example"},
                     body=urlencode({"name": "Ravi", "phone": "9123456789"}))
    assert elsewhere["statusCode"] == 403 and len(deps.aws.items) == before


def test_enquiries_stop_at_the_address_and_listing_limits(deps) -> None:
    cookies, csrf = sign_in_as(deps, "judges")
    listing_id = make_listing(deps, cookies, csrf)
    body = urlencode({"name": "Ravi", "phone": "9123456789"})
    hourly = deps.website.enquiry_per_address_hour
    for _ in range(hourly):
        assert call(deps, "POST", f"/l/{listing_id}/enquire", body=body,
                    headers=SAME)["statusCode"] == 303
    full = call(deps, "POST", f"/l/{listing_id}/enquire", body=body, headers=SAME)
    assert full["statusCode"] == 429 and "Try again in an hour." in full["body"]
    deps.clock.advance(hours=1)
    assert call(deps, "POST", f"/l/{listing_id}/enquire", body=body,
                headers=SAME)["statusCode"] == 303
    deps.website = website_config(enquiry_per_listing_day=hourly + 1)
    other = call(deps, "POST", f"/l/{listing_id}/enquire", body=body, headers=SAME,
                 source_ip="198.51.100.20")
    assert other["statusCode"] == 429 and "Try again tomorrow" in other["body"]


def test_rooms_and_the_start_view_come_from_the_owners_viewer(deps) -> None:
    cookies, csrf = sign_in_as(deps, "judges")
    listing_id = make_listing(deps, cookies, csrf)
    headers = {"x-csrf-token": csrf, **SAME}
    view = {"position": [0.5, 1.2, -2], "yaw": 90, "pitch": -10}
    for name in ("Kitchen", "Bedroom 1"):
        answer = call(deps, "POST", f"/api/listings/{listing_id}/rooms", cookies=cookies,
                      headers=headers, body=json.dumps({"name": name, "view": view}))
        assert answer["statusCode"] == 200 and json.loads(answer["body"])["name"] == name
    bad = call(deps, "POST", f"/api/listings/{listing_id}/rooms", cookies=cookies,
               headers=headers, body=json.dumps({"name": "Hall", "view": {"yaw": 1}}))
    assert bad["statusCode"] == 400
    assert call(deps, "POST", f"/api/listings/{listing_id}/view", cookies=cookies,
                headers=headers, body=json.dumps(view))["statusCode"] == 200
    html = call(deps, "GET", f"/l/{listing_id}")["body"]
    rooms = json.loads(re.search(r'data-rooms="([^"]+)"', html).group(1).replace("&quot;", '"'))
    assert [room["name"] for room in rooms] == ["Kitchen", "Bedroom 1"]
    shown = json.loads(re.search(r'data-settings="([^"]+)"', html).group(1).replace("&quot;", '"'))
    assert shown["start_view"] == {"pitch": -10.0, "position": [0.5, 1.2, -2.0], "yaw": 90.0}
    # The listing's tour walks its named rooms, in order.
    assert [stop["name"] for stop in shown["tour_stops"]] == ["Kitchen", "Bedroom 1"]
    assert shown["tour_stops"][0]["view"] == rooms[0]["view"]
    removed = call(deps, "POST", f"/listings/{listing_id}/rooms/remove", cookies=cookies,
                   body=f"csrf={csrf}&room=0", headers=SAME)
    assert removed["statusCode"] == 303
    left = listings.find(deps, listing_id)
    assert [room.name for room in left.rooms] == ["Bedroom 1"]
    assert left.start_view == {"position": [0.5, 1.2, -2.0], "yaw": 90.0, "pitch": -10.0}


def test_the_room_limit_holds(deps) -> None:
    deps.website = website_config(listing_max_rooms=1)
    cookies, csrf = sign_in_as(deps, "judges")
    listing_id = make_listing(deps, cookies, csrf)
    body = json.dumps({"name": "Kitchen", "view": {"position": [0, 0, 0], "yaw": 0, "pitch": 0}})
    headers = {"x-csrf-token": csrf}
    assert call(deps, "POST", f"/api/listings/{listing_id}/rooms", cookies=cookies,
                headers=headers, body=body)["statusCode"] == 200
    again = call(deps, "POST", f"/api/listings/{listing_id}/rooms", cookies=cookies,
                 headers=headers, body=body)
    assert again["statusCode"] == 400 and "at most 1 rooms" in json.loads(again["body"])["message"]


def test_editing_pausing_and_removing_a_listing(deps) -> None:
    cookies, csrf = sign_in_as(deps, "judges")
    listing_id = make_listing(deps, cookies, csrf)
    body = urlencode({"csrf": csrf, **FORM, "price": "38000", "title": "Corner flat"})
    saved = call(deps, "POST", f"/listings/{listing_id}", cookies=cookies, body=body, headers=SAME)
    assert saved["statusCode"] == 303 and saved["headers"]["Location"].endswith("?saved=1")
    assert "₹38,000 /month" in call(deps, "GET", f"/l/{listing_id}")["body"]
    bad = call(deps, "POST", f"/listings/{listing_id}", cookies=cookies, headers=SAME,
               body=urlencode({"csrf": csrf, **FORM, "area_sqft": "huge"}))
    assert bad["statusCode"] == 400 and "The area must be a whole number." in bad["body"]
    call(deps, "POST", f"/listings/{listing_id}/state", cookies=cookies,
         body=f"csrf={csrf}&state=paused", headers=SAME)
    paused = call(deps, "GET", f"/l/{listing_id}")
    assert paused["statusCode"] == 200 and "no longer available" in paused["body"]
    assert "Corner flat" not in paused["body"] and "₹38,000" not in paused["body"]
    assert call(deps, "POST", f"/l/{listing_id}/enquire", headers=SAME,
                body="name=R&phone=9123456789")["statusCode"] == 404
    assert call(deps, "GET", f"/l/{listing_id}/viewer/embed.js")["statusCode"] == 404
    call(deps, "POST", f"/listings/{listing_id}/state", cookies=cookies,
         body=f"csrf={csrf}&state=removed", headers=SAME)
    assert call(deps, "GET", f"/l/{listing_id}")["statusCode"] == 404
    assert "Corner flat" not in call(deps, "GET", "/listings", cookies=cookies)["body"]
    assert call(deps, "GET", f"/listings/{listing_id}", cookies=cookies)["statusCode"] == 404


def test_nobody_else_can_see_or_change_a_listings_owner_pages(deps) -> None:
    cookies, csrf = sign_in_as(deps, "judges")
    listing_id = make_listing(deps, cookies, csrf)
    other, other_csrf = sign_in_as(deps, "other")
    before = dict(deps.aws.items)
    assert call(deps, "GET", f"/listings/{listing_id}", cookies=other)["statusCode"] == 404
    for path, body in ((f"/listings/{listing_id}", urlencode({"csrf": other_csrf, **FORM})),
                       (f"/listings/{listing_id}/state", f"csrf={other_csrf}&state=removed"),
                       (f"/listings/{listing_id}/rooms/remove", f"csrf={other_csrf}&room=0")):
        assert call(deps, "POST", path, cookies=other, body=body, headers=SAME)["statusCode"] == 404
    room = call(deps, "POST", f"/api/listings/{listing_id}/rooms", cookies=other,
                headers={"x-csrf-token": other_csrf},
                body=json.dumps({"name": "x", "view": {"position": [0, 0, 0], "yaw": 0, "pitch": 0}}))
    assert room["statusCode"] == 404
    assert "2 BHK" not in call(deps, "GET", "/listings", cookies=other)["body"]
    assert deps.aws.items == before


def test_a_malformed_listing_id_is_the_404_with_no_table_read(deps) -> None:
    deps.aws.calls.clear()
    for path in ("/l/short", "/l/ABCDEFGHJK", "/l/abcdefghj1", "/l/..%2F..%2Fx"):
        answer = call(deps, "GET", path)
        assert answer["statusCode"] == 404 and answer["body"] == pages.not_found_page()
    assert deps.aws.calls == []


def test_the_landing_page_is_for_signed_out_visitors(deps) -> None:
    landing = call(deps, "GET", "/")
    assert landing["statusCode"] == 200 and "Any place," in landing["body"]
    assert 'href="/signin"' in landing["body"] and "csrf" not in landing["body"]
    cookies, _ = sign_in_as(deps, "judges")
    signed = call(deps, "GET", "/", cookies=cookies)
    assert signed["statusCode"] == 303 and signed["headers"]["Location"] == "/jobs"


def test_a_finished_tours_page_offers_a_listing_to_its_owner(deps) -> None:
    cookies, _ = sign_in_as(deps, "judges")
    html = call(deps, "GET", f"/jobs/{JOB_ID}", cookies=cookies)["body"]
    assert f'href="/listings/new?job={JOB_ID}">Make a listing</a>' in html


def test_free_from_is_now_or_a_date() -> None:
    details = check_details(FORM, website_config())
    assert listings.free_from(details, date(2026, 12, 1)) == "1 Jan 2027"
    assert listings.free_from(details, date(2027, 1, 2)) == "Now"


HOSTILE = ['<script>alert(1)</script>', '"><img src=x onerror=alert(1)>', "' onmouseover='x"]


@pytest.mark.parametrize("value", HOSTILE)
def test_listing_values_are_escaped_on_every_listing_page(value: str) -> None:
    wc = website_config()
    details = check_details({**FORM, "title": value, "locality": value, "description": value,
                             "contact_name": value, "contact_email": ""}, wc)
    listing = listings.Listing(listing_id="abcdefghjk", account="judges", job_id=JOB_ID,
                               state="live", details=details,
                               rooms=(listings.Room(name=value, view={"position": [0, 0, 0],
                                                                      "yaw": 0, "pitch": 0}),))
    enquiry = listings.Enquiry(enquiry_id="1764590400-00000000", listing_id="abcdefghjk",
                               name=value, phone=None, email=None, message=value, visit=True,
                               visit_time=value, created_at=1764590400)
    from tests.test_website_pages import view
    built = [
        pages.listing_public_page(listing, link=value, viewer=None, tour_state="making", wc=wc,
                                  today=date(2026, 12, 1), error=value, values={"name": value}),
        pages.listings_page([(listing, value, 1)], csrf=value),
        pages.enquiries_page([enquiry], {"abcdefghjk": value}, csrf=value, keep_days=90),
        pages.listing_manage_page(listing, csrf=value, wc=wc, link=value, view=view(),
                                  viewer=None, new_enquiries=0, error=value),
    ]
    for html in built:
        assert "<script>alert" not in html and "<img" not in html and "onmouseover='" not in html

"""The website behind splattr.voxelis.in's Worker, app/proxy.py: the origin a visitor is on, form
posts from the custom domain, share links on it, and the visitor's own address only with the
Worker's secret."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app import proxy
from app.handler import handle
from app.sessions import SIGNIN_COOKIE
from app.web import Request
from tests.website_helpers import (JOB_ID, event, make_account_item, seed_job, sign_in_as,
                                   website, website_config)

HOST = "abc123.lambda-url.us-east-1.on.aws"
SITE = "https://splattr.voxelis.in"
SECRET = "worker-secret-for-tests"
DIGEST = hashlib.sha256(SECRET.encode()).hexdigest()


def request(headers: dict[str, str], source_ip: str = "198.51.100.1") -> Request:
    return Request(method="GET", path="/", query={}, headers=headers, cookies={}, body=b"",
                   source_ip=source_ip, host=HOST)


def test_the_origin_is_the_custom_domain_only_when_the_worker_names_it() -> None:
    wc = website_config()
    assert wc.site_origin == SITE
    assert proxy.own_origin(request({"x-forwarded-host": "splattr.voxelis.in"}), wc) == SITE
    for headers in ({}, {"x-forwarded-host": "evil.example"}, {"x-forwarded-host": ""}):
        assert proxy.own_origin(request(headers), wc) == f"https://{HOST}"


def test_the_visitors_address_needs_the_workers_secret() -> None:
    trusted = website_config(proxy_secret_sha256=DIGEST)
    vouched = {"x-splattr-proxy": SECRET, "x-splattr-client-ip": "203.0.113.9"}
    assert proxy.through_proxy(request(vouched), trusted).source_ip == "203.0.113.9"
    six = {**vouched, "x-splattr-client-ip": "2001:db8::1"}
    assert proxy.through_proxy(request(six), trusted).source_ip == "2001:db8::1"
    for headers in ({"x-splattr-client-ip": "203.0.113.9"},
                    {**vouched, "x-splattr-proxy": "wrong"},
                    {**vouched, "x-splattr-client-ip": "not an address"}):
        assert proxy.through_proxy(request(headers), trusted).source_ip == "198.51.100.1"
    # With no hash in config.toml, nobody is trusted, the Worker included.
    untrusted = website_config(proxy_secret_sha256="")
    assert proxy.through_proxy(request(vouched), untrusted).source_ip == "198.51.100.1"
    # The real config.toml trusts only the real Worker's secret, never the tests' one.
    real = website_config()
    assert len(real.proxy_secret_sha256) == 64 and real.proxy_secret_sha256 != DIGEST
    assert proxy.through_proxy(request(vouched), real).source_ip == "198.51.100.1"


@given(st.dictionaries(st.sampled_from(["x-splattr-proxy", "x-splattr-client-ip",
                                        "x-forwarded-host", "x-forwarded-for"]),
                       st.text(max_size=40), max_size=4))
def test_property_no_header_without_the_secret_changes_the_address(headers) -> None:
    wc = website_config(proxy_secret_sha256=DIGEST)
    if headers.get("x-splattr-proxy") == SECRET:
        return
    assert proxy.through_proxy(request(headers), wc).source_ip == "198.51.100.1"
    assert proxy.own_origin(request(headers), wc) in (SITE, f"https://{HOST}")


@pytest.mark.parametrize("value", ["abc", "A" * 64, "g" * 64, 5])
def test_a_bad_proxy_hash_is_refused_by_name(value) -> None:
    from splatpipe.errors import PipelineError
    with pytest.raises(PipelineError, match="proxy_secret_sha256"):
        website_config(proxy_secret_sha256=value)


def test_a_bad_site_origin_is_refused_by_name() -> None:
    from splatpipe.errors import PipelineError
    for value in ("http://splattr.voxelis.in", "https://splattr.voxelis.in/", ""):
        with pytest.raises(PipelineError, match="site_origin"):
            website_config(site_origin=value)


def test_forms_from_the_custom_domain_work_and_others_are_refused(tmp_path: Path) -> None:
    deps = website(tmp_path)
    cookies, csrf = sign_in_as(deps, "judges")
    other = handle(event("POST", "/signout", cookies=cookies, body=f"csrf={csrf}",
                         headers={"origin": "https://splattr.evil.example"}), deps, deps.clock())
    assert other["statusCode"] == 403
    out = handle(event("POST", "/signout", cookies=cookies, body=f"csrf={csrf}",
                       headers={"origin": SITE, "sec-fetch-site": "same-origin",
                                "x-forwarded-host": "splattr.voxelis.in"}), deps, deps.clock())
    assert out["statusCode"] == 303 and out["headers"]["Location"] == "/signin"


def test_a_share_link_made_through_the_worker_is_on_the_custom_domain(tmp_path: Path) -> None:
    deps = website(tmp_path)
    cookies, csrf = sign_in_as(deps, "judges")
    seed_job(deps)
    through = handle(event("POST", f"/jobs/{JOB_ID}/share", cookies=cookies, body=f"csrf={csrf}",
                           headers={"origin": SITE, "x-forwarded-host": "splattr.voxelis.in"}),
                     deps, deps.clock())
    assert f'value="{SITE}/shared/' in through["body"]
    direct = handle(event("POST", f"/jobs/{JOB_ID}/share", cookies=cookies, body=f"csrf={csrf}"),
                    deps, deps.clock())
    assert f'value="https://{HOST}/shared/' in direct["body"]


def test_failed_sign_ins_count_by_the_visitors_address_behind_the_worker(tmp_path: Path) -> None:
    deps = website(tmp_path, wc_overrides={"proxy_secret_sha256": DIGEST})
    make_account_item(deps, "judges", "right-password")
    token = "T" * 43
    for visitor in ("203.0.113.1", "203.0.113.2"):
        handle(event("POST", "/signin", cookies={SIGNIN_COOKIE: token},
                     body=f"csrf={token}&name=judges&password=nope", source_ip="104.16.0.1",
                     headers={"x-splattr-proxy": SECRET, "x-splattr-client-ip": visitor}),
               deps, deps.clock())
    partitions = {pk for pk, _ in deps.aws.items if pk.startswith("signin#")}
    assert partitions == {"signin#203.0.113.1", "signin#203.0.113.2"}

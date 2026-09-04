"""Alert-email parsing. Pure functions, no credentials, no network."""

from __future__ import annotations

import base64
from pathlib import Path

from jobleads import gmail_poller

HTML = (Path(__file__).parent / "fixtures" / "alert_email.html").read_text("utf-8")


def listings():
    return {l["job_id"]: l for l in gmail_poller.parse_alert_html(HTML)}


def test_finds_every_listing_once():
    found = listings()
    assert set(found) == {"4012345678", "4099887766", "4055551111"}


def test_title_company_location():
    found = listings()
    first = found["4012345678"]
    assert first["title"] == "Frontend Engineer (React)"
    assert first["company"] == "Acme Lending"
    assert first["location"] == "Gurugram, Haryana, India (Hybrid)"


def test_company_containing_a_city_is_not_read_as_the_location():
    second = listings()["4099887766"]
    assert second["company"] == "Delhi Fintech Technologies Pvt Ltd"
    assert second["location"].startswith("Noida")


def test_chrome_anchors_are_ignored():
    """'View job', 'See all jobs' and the logo link must not become listings."""
    titles = {l["title"] for l in gmail_poller.parse_alert_html(HTML)}
    assert not {"View job", "See all jobs", "Unsubscribe"} & titles


def test_card_noise_is_stripped():
    for listing in gmail_poller.parse_alert_html(HTML):
        for field in ("company", "location"):
            assert "ago" not in (listing[field] or "")
            assert "recruiting" not in (listing[field] or "").lower()
            assert "applicant" not in (listing[field] or "").lower()


def test_listing_to_lead():
    listing = listings()["4012345678"]
    lead = gmail_poller.listing_to_lead(listing, muted=set())
    assert lead["ext_id"] == "gmail:4012345678"
    assert lead["source"] == "gmail"
    assert lead["post_url"] == "https://www.linkedin.com/jobs/view/4012345678/"
    assert lead["status"] == "new"
    # React + fintech(lending) + NCR
    assert lead["fit_score"] >= 7
    assert listing["apply_url"] in lead["links"]


def test_no_listings_from_an_unrelated_email():
    assert gmail_poller.parse_alert_html("<p>Your invoice is ready</p>") == []


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode()


def test_html_from_payload_prefers_html_and_walks_nested_parts():
    payload = {
        "mimeType": "multipart/alternative",
        "parts": [
            {"mimeType": "text/plain", "body": {"data": _b64("plain version")}},
            {
                "mimeType": "multipart/related",
                "parts": [{"mimeType": "text/html", "body": {"data": _b64("<b>html</b>")}}],
            },
        ],
    }
    assert gmail_poller.html_from_payload(payload) == "<b>html</b>"


def test_html_from_payload_falls_back_to_plain_text():
    payload = {"mimeType": "text/plain", "body": {"data": _b64("just text")}}
    assert gmail_poller.html_from_payload(payload) == "just text"

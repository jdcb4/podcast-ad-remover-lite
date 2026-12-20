from xml.etree.ElementTree import Element, SubElement, fromstring

import pytest

import app.core.utils as utils
from app.core.config import settings
from app.core.rss_gen import cdata, get_feed_base_url, serialize_rss


def test_serialize_rss_emits_html_description_as_cdata() -> None:
    description = (
        '<p>Hosted by <a href="https://example.com">Example</a></p><p>Tom &amp; Jerry&nbsp;</p>'
    )
    rss = Element("rss")
    item = SubElement(rss, "item")
    SubElement(item, "description").text = cdata(description)

    xml = serialize_rss(rss)
    parsed_description = fromstring(xml).findtext("./item/description")

    assert parsed_description == description
    assert f"<![CDATA[{description}]]>" in xml
    assert "&lt;p&gt;Hosted by" not in xml


def test_serialize_rss_safely_round_trips_cdata_terminator_text() -> None:
    rss = Element("rss")
    item = SubElement(rss, "item")
    SubElement(item, "description").text = cdata("before ]]> after")

    xml = serialize_rss(rss)

    assert fromstring(xml).findtext("./item/description") == "before ]]> after"
    assert "<![CDATA[before ]]]]><![CDATA[> after]]>" in xml


def test_serialize_rss_restores_cdata_marker_after_serialization() -> None:
    rss = Element("rss")
    description = SubElement(SubElement(rss, "item"), "description")
    description.text = cdata("<p>Notes</p>")

    serialize_rss(rss)

    assert description.text == "<p>Notes</p>"
    assert type(description.text).__name__ == "_CDATA"


def test_feed_base_url_prefers_configured_external_url() -> None:
    assert (
        get_feed_base_url({"app_external_url": "https://podcasts.example.com/"})
        == "https://podcasts.example.com"
    )


def test_feed_base_url_preserves_existing_lan_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "BASE_URL", "http://localhost:9000")
    monkeypatch.setattr(utils, "get_lan_ip", lambda: "192.168.1.20")

    assert get_feed_base_url({"app_external_url": ""}) == "http://192.168.1.20:9000"

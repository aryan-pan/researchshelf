import io
from pathlib import Path

from conftest import auth, refresh_inbox
from fastapi.testclient import TestClient
from pypdf import PdfReader
from test_annotations import seed_paper
from test_api import create_library

from researchshelf import discovery

RSS = """<?xml version="1.0"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel>
    <title>Journal of Attention Studies</title>
    <item>
      <title>A Fresh Feed Paper</title>
      <link>https://journal.example/articles/fresh</link>
      <pubDate>Mon, 01 Jun 2026 00:00:00 GMT</pubDate>
      <description>&lt;p&gt;An &lt;b&gt;interesting&lt;/b&gt; abstract with a doi:
        https://doi.org/10.5555/fresh.1 inside.&lt;/p&gt;</description>
      <dc:creator>Ada Lovelace</dc:creator>
    </item>
  </channel>
</rss>
"""

ATOM_FEED = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Lab Blog</title>
  <entry>
    <title>Atom Entry Paper</title>
    <link rel="alternate" href="https://lab.example/posts/atom-entry"/>
    <published>2026-05-02T00:00:00Z</published>
    <summary>Summary text.</summary>
    <author><name>Grace Hopper</name></author>
  </entry>
</feed>
"""


def test_parse_feed_rss_and_atom():
    title, items = discovery.parse_feed(RSS)
    assert title == "Journal of Attention Studies"
    assert items == [
        {
            "title": "A Fresh Feed Paper",
            "authors": ["Ada Lovelace"],
            "year": 2026,
            "venue": "Journal of Attention Studies",
            "doi": "10.5555/fresh.1",
            "arxiv_id": None,
            "abstract": "An interesting abstract with a doi: https://doi.org/10.5555/fresh.1 inside.",
            "url": "https://journal.example/articles/fresh",
            "source": "feed",
            "reason": "From feed: Journal of Attention Studies",
        }
    ]
    title, items = discovery.parse_feed(ATOM_FEED)
    assert title == "Lab Blog"
    assert items[0]["title"] == "Atom Entry Paper"
    assert items[0]["authors"] == ["Grace Hopper"]
    assert items[0]["url"] == "https://lab.example/posts/atom-entry"


def test_project_feeds_fill_inbox(client: TestClient, admin_token: str, monkeypatch):
    project = client.post(
        "/api/projects", json={"name": "P"}, headers=auth(admin_token)
    ).json()
    monkeypatch.setattr(
        discovery, "fetch_feed", lambda url, timeout=15: discovery.parse_feed(RSS)
    )
    feed = client.post(
        f"/api/projects/{project['id']}/feeds",
        json={"url": "https://journal.example/rss"},
        headers=auth(admin_token),
    ).json()
    assert feed["title"] == ""
    assert refresh_inbox(client, admin_token, project) == {"added": 1, "duplicates": 0}
    feeds = client.get(f"/api/projects/{project['id']}/feeds", headers=auth(admin_token)).json()
    assert feeds[0]["title"] == "Journal of Attention Studies"

    inbox = client.get(
        f"/api/projects/{project['id']}/suggestions", headers=auth(admin_token)
    ).json()
    assert [s["title"] for s in inbox] == ["A Fresh Feed Paper"]
    assert inbox[0]["source"] == "feed"

    # Refresh pulls the feed again; the same entry stays deduplicated.
    result = refresh_inbox(client, admin_token, project)
    assert result == {"added": 0, "duplicates": 1}

    client.delete(
        f"/api/projects/{project['id']}/feeds/{feed['id']}", headers=auth(admin_token)
    )
    assert (
        client.get(f"/api/projects/{project['id']}/feeds", headers=auth(admin_token)).json()
        == []
    )


def test_saved_searches(client: TestClient, admin_token: str, library_dir: Path):
    library_id = create_library(client, admin_token, library_dir)
    saved = client.post(
        f"/api/libraries/{library_id}/searches",
        json={"name": "Unread attention", "query": "attention", "status": "unread"},
        headers=auth(admin_token),
    ).json()
    listed = client.get(
        f"/api/libraries/{library_id}/searches", headers=auth(admin_token)
    ).json()
    assert [s["name"] for s in listed] == ["Unread attention"]
    assert listed[0]["query"] == "attention"

    client.delete(
        f"/api/libraries/{library_id}/searches/{saved['id']}", headers=auth(admin_token)
    )
    assert (
        client.get(f"/api/libraries/{library_id}/searches", headers=auth(admin_token)).json()
        == []
    )


def test_annotated_pdf_export(client: TestClient, admin_token: str, library_dir: Path):
    paper = seed_paper(client, admin_token, library_dir)
    annotation = client.post(
        f"/api/papers/{paper['id']}/annotations",
        json={"page": 1, "rects": [[0.1, 0.2, 0.9, 0.25]],
              "quote": "key passage", "color": "green",
              "comment": "worth a look"},
        headers=auth(admin_token),
    ).json()
    client.post(
        f"/api/annotations/{annotation['id']}/comments",
        json={"content": "agreed"},
        headers=auth(admin_token),
    )

    resp = client.get(f"/api/papers/{paper['id']}/export.pdf", headers=auth(admin_token))
    assert resp.status_code == 200
    assert resp.content.startswith(b"%PDF")

    reader = PdfReader(io.BytesIO(resp.content))
    annots = reader.pages[0].get("/Annots") or []
    highlights = [a.get_object() for a in annots if a.get_object()["/Subtype"] == "/Highlight"]
    assert len(highlights) == 1
    contents = str(highlights[0]["/Contents"])
    assert "worth a look" in contents
    assert "agreed" in contents
    assert str(highlights[0]["/T"]) == "Admin"
    # Highlight sits in the upper portion of the page (y flipped correctly).
    rect = [float(v) for v in highlights[0]["/Rect"]]
    page_height = float(reader.pages[0].mediabox.height)
    assert rect[1] > page_height / 2


def test_feeds_honor_discovery_switch(client: TestClient, admin_token: str, monkeypatch):
    fetched = []

    def fake_fetch(url, timeout=15):
        fetched.append(url)
        return discovery.parse_feed(RSS)

    monkeypatch.setattr(discovery, "fetch_feed", fake_fetch)
    project = client.post(
        "/api/projects", json={"name": "P"}, headers=auth(admin_token)
    ).json()
    client.put(
        "/api/server-settings", json={"discovery_enabled": "0"}, headers=auth(admin_token)
    )

    resp = client.post(
        f"/api/projects/{project['id']}/feeds",
        json={"url": "https://journal.example/rss"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 201, resp.text
    feed = resp.json()
    assert feed["url"] == "https://journal.example/rss"
    assert feed["title"] == ""
    result = refresh_inbox(client, admin_token, project)
    assert result == {"added": 0, "duplicates": 0}
    assert fetched == []
    assert client.get(
        f"/api/projects/{project['id']}/suggestions", headers=auth(admin_token)
    ).json() == []

    # Turning discovery back on picks the saved subscription up on refresh.
    client.put(
        "/api/server-settings", json={"discovery_enabled": "1"}, headers=auth(admin_token)
    )
    result = refresh_inbox(client, admin_token, project)
    assert result == {"added": 1, "duplicates": 0}
    assert fetched == ["https://journal.example/rss"]
    feeds = client.get(
        f"/api/projects/{project['id']}/feeds", headers=auth(admin_token)
    ).json()
    assert feeds[0]["title"] == "Journal of Attention Studies"

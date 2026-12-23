from pathlib import Path

import pytest

VERSION = (Path(__file__).parents[2] / "VERSION").read_text("utf-8").strip()


async def test_health(client):
    r = await client.get("/api/health")
    assert r.json() == {"ok": True, "version": VERSION}


async def test_index_served(client):
    assert "<html" in (await client.get("/")).text


async def test_unknown_api_is_404_not_index(client):
    assert (await client.get("/api/nope")).status_code == 404


@pytest.mark.parametrize("path", ["/", "/index.html", "/js/main.js", "/css/app.css"])
async def test_frontend_is_revalidated_on_every_load(client, path):
    # Without this an update could mix old and new modules, and old JS report the new version healthy.
    first = await client.get(path)
    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-cache"
    for header, sent_back in (("etag", "if-none-match"), ("last-modified", "if-modified-since")):
        again = await client.get(path, headers={sent_back: first.headers[header]})
        assert again.status_code == 304
        assert again.headers["cache-control"] == "no-cache"


async def test_api_responses_get_no_cache_header(client):
    assert "cache-control" not in (await client.get("/api/health")).headers

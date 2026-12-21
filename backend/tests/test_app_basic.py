async def test_health(client):
    r = await client.get("/api/health")
    assert r.json() == {"ok": True, "version": "0.1.0"}


async def test_index_served(client):
    assert "<html" in (await client.get("/")).text


async def test_unknown_api_is_404_not_index(client):
    assert (await client.get("/api/nope")).status_code == 404

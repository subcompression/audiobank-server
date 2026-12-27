from __future__ import annotations


def test_library_artists_lists_album_artists(client, fake_lms):
    r = client.get("/api/library/artists")
    assert r.status_code == 200
    rows = r.json()
    assert [a["name"] for a in rows] == ["Miles Davis", "Radiohead", "John Coltrane"]
    assert all({"lms_id", "artist_id", "image"} <= set(a) for a in rows)
    sent = [c for _, c in fake_lms.calls if c and c[0] == "artists"]
    assert any("role_id:ALBUMARTIST" in c for c in sent)

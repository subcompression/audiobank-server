"""Every name in the app is a link: artists resolve by LMS contributor id or by plain name."""


def test_track_artist_by_lms_id_is_created_on_the_fly(client):
    # John Coltrane is no album artist, so the album sync never created a row for him
    r = client.get("/api/artists/lms/9")
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "John Coltrane"
    assert body["lms_contributor_id"] == 9 and body["in_library"] is True
    # second call returns the same row
    assert client.get("/api/artists/lms/9").json()["id"] == body["id"]
    assert client.get("/api/artists/lms/999").status_code == 404


def test_by_name_reuses_library_artist(client):
    # run the sync to completion (POST /api/library/sync only starts it in the background)
    client.portal.call(lambda: client.app.state.library_sync.sync(force=True))
    by_lms = client.get("/api/artists/lms/6").json()
    by_name = client.get("/api/artists/by-name", params={"name": "radiohead"}).json()
    assert by_name["id"] == by_lms["id"] and by_name["name"] == "Radiohead"


def test_by_name_finds_contributor_in_lms(client):
    body = client.get("/api/artists/by-name", params={"name": "John Coltrane"}).json()
    assert body["lms_contributor_id"] == 9 and body["in_library"] is True


def test_by_name_unknown_artist_gets_a_row_for_enrichment(client):
    body = client.get("/api/artists/by-name", params={"name": "Grace Davidson"}).json()
    assert body["name"] == "Grace Davidson"
    assert body["in_library"] is False and body["lms_contributor_id"] is None
    assert body["sources"]["musicbrainz_artist"]["status"] in {"pending", "disabled"}
    again = client.get("/api/artists/by-name", params={"name": "Grace Davidson"}).json()
    assert again["id"] == body["id"]

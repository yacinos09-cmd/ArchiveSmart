"""Bibliothèque classée par collection, puis année et mois de tournage."""
import shutil

import pytest

from archivision.services.admin_service import AdminService
from archivision.services.auth_service import login
from archivision.services.library_service import NO_COLLECTION, UNKNOWN, LibraryService


@pytest.fixture()
def classified(con, admin, sample_video, tmp_path):
    adm = AdminService(con, admin)
    jt, rep = adm.create_collection("JT"), adm.create_collection("Reportages")
    adm.create_collection("Vide")
    secret = adm.create_collection("Confidentiel", restricted=True)
    lib = LibraryService(con, admin)
    for name, coll, date in [("jt1", jt, "2016-03-04"), ("jt2", jt, "2016-03-20"), ("jt3", jt, "2016-11-02"),
                             ("jt4", jt, "2019-05-01"), ("r1", rep, "2018"), ("r2", rep, None),
                             ("x", None, "2020-01-01"), ("s", secret, "2016-03-01")]:
        f = tmp_path / f"{name}.mp4"
        shutil.copy(sample_video, f)
        with open(f, "ab") as fh:
            fh.write(name.encode())
        lib.import_files([f], coll, {"shot_date": date} if date else {})
    return {"lib": lib, "jt": jt, "rep": rep, "secret": secret}


def test_tree_collection_year_month(con, admin, classified):
    tree = classified["lib"].tree()
    names = [c["name"] for c in tree]
    assert names == ["Confidentiel", "JT", "Reportages", "Vide", "Sans collection"]
    jt = next(c for c in tree if c["name"] == "JT")
    assert jt["n"] == 4 and [y["year"] for y in jt["years"]] == [2019, 2016]          # années récentes d'abord
    y2016 = jt["years"][1]
    assert [(m["month"], m["n"]) for m in y2016["months"]] == [(3, 2), (11, 1)]
    rep = next(c for c in tree if c["name"] == "Reportages")
    assert [y["year"] for y in rep["years"]] == [2018, None]                          # date inconnue en dernier
    assert rep["years"][0]["months"] == [{"month": None, "n": 1}]                     # « 2018 » sans mois
    assert next(c for c in tree if c["name"] == "Vide")["n"] == 0
    assert tree[-1]["id"] == NO_COLLECTION and tree[-1]["n"] == 1


def test_list_media_filters(con, admin, classified):
    lib = classified["lib"]
    names = lambda **kw: [m["file_name"] for m in lib.list_media(**kw)]                # noqa: E731
    assert names(collection_id=classified["jt"], year=2016, month=3) == ["jt2.mp4", "jt1.mp4"]
    assert names(collection_id=classified["jt"], year=2016) == ["jt3.mp4", "jt2.mp4", "jt1.mp4"]
    assert names(collection_id=classified["rep"], year=UNKNOWN) == ["r2.mp4"]
    assert names(collection_id=classified["rep"], year=2018, month=UNKNOWN) == ["r1.mp4"]
    assert names(collection_id=NO_COLLECTION) == ["x.mp4"]
    assert names(year=2016, month=3) == ["jt2.mp4", "jt1.mp4", "s.mp4"]
    assert names()[0] == "x.mp4" and names()[-1] == "r2.mp4"                         # du plus récent au sans date


def test_tree_hides_restricted_collections(con, admin, classified):
    adm = AdminService(con, admin)
    role = con.execute("SELECT id FROM roles WHERE name='Documentaliste'").fetchone()[0]
    adm.create_user("doc", "Document123", role)
    tree = LibraryService(con, login(con, "doc", "Document123")).tree()
    assert "Confidentiel" not in [c["name"] for c in tree]
    jt = next(c for c in tree if c["name"] == "JT")
    assert jt["n"] == 4

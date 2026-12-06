"""Menus « année » et « collection » de la barre de recherche, ouverture du dossier d'un résultat."""
import shutil
import sys
import threading
from pathlib import Path

import pytest

from archivision.config import db_path
from archivision.indexing.supervisor import run_indexer
from archivision.services.admin_service import AdminService
from archivision.services.auth_service import login
from archivision.services.authorization import PermissionDenied
from archivision.services.export_service import ExportService
from archivision.services.library_service import LibraryService
from archivision.services.search_service import SearchService


@pytest.fixture()
def two_years(con, admin, sample_video, tmp_path):
    """Même vidéo (même transcription de démonstration) en deux exemplaires : 2015/JT et 2019/Reportages."""
    adm = AdminService(con, admin)
    jt = adm.create_collection("JT")
    rep = adm.create_collection("Reportages")
    adm.create_collection("Vide")                                   # aucune vidéo : absente du menu
    secret = adm.create_collection("Confidentiel", restricted=True)
    copy = tmp_path / "autre dossier é" / "reportage 2019.mp4"
    copy.parent.mkdir()
    shutil.copy(sample_video, copy)
    copy.write_bytes(copy.read_bytes() + b"\0")                    # empreinte différente : pas un doublon
    lib = LibraryService(con, admin)
    lib.import_files([sample_video], jt, {"shot_date": "2015-06-01"})
    lib.import_files([copy], rep, {"shot_date": "2019-03-12"})
    run_indexer(str(db_path()), threading.Event(), once=True)
    ids = {m["file_name"]: m["id"] for m in lib.list_media()}
    return {"jt": jt, "rep": rep, "secret": secret, "a": ids[sample_video.name], "b": ids[copy.name],
            "copy": copy}


def test_facets_and_filters(con, admin, two_years):
    s = SearchService(con, admin)
    years, colls = s.facets()
    assert years == [2019, 2015]
    assert [n for _, n in colls] == ["JT", "Reportages"]

    all_hits = s.search("hôpital")
    assert {h.media_id for h in all_hits} == {two_years["a"], two_years["b"]}
    assert {h.media_id for h in s.search("hôpital", year=2019)} == {two_years["b"]}
    assert {h.media_id for h in s.search("hôpital", collection_id=two_years["jt"])} == {two_years["a"]}
    assert s.search("hôpital", year=2019, collection_id=two_years["jt"]) == []
    # le menu l'emporte sur un « collection: » tapé dans la requête
    assert {h.media_id for h in s.search("hôpital collection:Reportages", collection_id=two_years["jt"])} \
        == {two_years["a"]}


def test_facets_respect_restricted_collections(con, admin, two_years):
    lib = LibraryService(con, admin)
    lib.update_metadata(two_years["b"], {"collection_id": two_years["secret"]})
    adm = AdminService(con, admin)
    role = con.execute("SELECT id FROM roles WHERE name='Documentaliste'").fetchone()[0]
    adm.create_user("doc", "Document123", role)
    doc = SearchService(con, login(con, "doc", "Document123"))
    years, colls = doc.facets()
    assert years == [2015] and [n for _, n in colls] == ["JT"]          # ni l'année ni le nom confidentiels
    assert doc.search("hôpital", collection_id=two_years["secret"]) == []


def test_reveal_file(con, admin, two_years, monkeypatch):
    path = ExportService(con, admin).reveal(two_years["b"])
    assert Path(path) == two_years["copy"]
    assert "media.revealed" in [r["action"] for r in AdminService(con, admin).audit_entries()]
    # un Documentaliste (pas le droit « Copier le fichier original ») ne peut pas ouvrir le dossier
    role = con.execute("SELECT id FROM roles WHERE name='Documentaliste'").fetchone()[0]
    AdminService(con, admin).create_user("doc2", "Document123", role)
    with pytest.raises(PermissionDenied):
        ExportService(con, login(con, "doc2", "Document123")).reveal(two_years["b"])
    # fichier débranché / déplacé : message clair
    two_years["copy"].rename(two_years["copy"].with_name("ailleurs.mp4"))
    with pytest.raises(FileNotFoundError):
        ExportService(con, admin).reveal(two_years["b"])


def test_reveal_commands(monkeypatch):
    pytest.importorskip("PySide6.QtWidgets")
    from archivision.ui import common

    p = Path("/archives/JT 2015/sujet é.mp4")
    monkeypatch.setattr(sys, "platform", "win32")
    assert common.reveal_command(p) == f'explorer /select,"{p}"'
    monkeypatch.setattr(sys, "platform", "darwin")
    assert common.reveal_command(p) == ["open", "-R", str(p)]
    monkeypatch.setattr(sys, "platform", "linux")
    assert common.reveal_command(p) == ["xdg-open", str(p.parent)]

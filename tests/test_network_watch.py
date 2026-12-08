"""Disques réseau (adresse IP), dossiers suivis (nouvelles vidéos à l'ouverture), vidéos d'un visage fréquent."""
import shutil
import subprocess
import sys
import threading

import pytest

from archivision.config import db_path
from archivision.indexing import jobs as jobq
from archivision.indexing.supervisor import run_indexer
from archivision.infra import network
from archivision.services.admin_service import AdminService
from archivision.services.auth_service import login
from archivision.services.authorization import PermissionDenied
from archivision.services.library_service import LibraryService
from archivision.services.watch_service import WatchService


def index_all():
    run_indexer(str(db_path()), threading.Event(), once=True)


# ---------------------------------------------------------------- adresses réseau
@pytest.mark.parametrize("text, host, share, sub", [
    (r"\\192.168.1.20\Archives", "192.168.1.20", "Archives", ""),
    (r"\\192.168.1.20\Archives\JT 2016\Mai", "192.168.1.20", "Archives", "JT 2016/Mai"),
    ("smb://192.168.1.20/Archives/JT", "192.168.1.20", "Archives", "JT"),
    ("SMB://nas-archives.local/Vid%C3%A9os", "nas-archives.local", "Vidéos", ""),
    ("//admin@10.0.0.5/partage/", "10.0.0.5", "partage", ""),
    ("192.168.1.20/Archives", "192.168.1.20", "Archives", ""),
    ('"\\\\SERVEUR\\Média"', "SERVEUR", "Média", ""),
])
def test_parse_address(text, host, share, sub):
    ns = network.parse_address(text)
    assert (ns.host, ns.share, ns.subpath) == (host, share, sub)


@pytest.mark.parametrize("text", ["", "192.168.1.20", r"\\192.168.1.20", "smb://serv eur/x", "http://"])
def test_parse_address_errors(text):
    with pytest.raises(network.NetworkError):
        network.parse_address(text)


def test_share_forms_and_mac_helpers():
    ns = network.parse_address(r"\\192.168.1.20\Archives\JT")
    assert ns.unc == r"\\192.168.1.20\Archives\JT" and ns.url == "smb://192.168.1.20/Archives"
    assert ns.key == "192.168.1.20/archives"
    script = network.mac_mount_script(network.parse_address("smb://nas/Mes Vidéos"), 'jean"x', 'p\\a"ss')
    assert script == ('mount volume "smb://nas/Mes%20Vid%C3%A9os" as user name "jean\\"x" '
                      'with password "p\\\\a\\"ss"')
    table = network.parse_mount_table(
        "/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)\n"
        "//jean@192.168.1.20/Archives on /Volumes/Archives (smbfs, nodev, nosuid, mounted by jean)\n"
        "//GUEST:@NAS/Mes%20Vid%C3%A9os on /Volumes/Mes Vidéos-1 (smbfs, nodev, nosuid)\n")
    assert table == {"/Volumes/Archives": "192.168.1.20/archives", "/Volumes/Mes Vidéos-1": "nas/mes vidéos"}
    assert network.reconnect("MNT:/media/x") is None and network.reconnect("DRIVE:E:") is None
    assert network.reachable("127.0.0.1", timeout=0.5) in (True, False)


@pytest.mark.skipif(sys.platform != "win32", reason="Gestionnaire d'identification Windows")
def test_windows_credentials_roundtrip():
    host = "archivision-test.invalid"
    network.win_delete_credential(host)
    network.win_save_credential(host, "ARCHIVES\\jean", "Mot de passe é!")
    assert network.win_credential_user(host) == "ARCHIVES\\jean"
    assert network.win_delete_credential(host) and network.win_credential_user(host) is None


@pytest.mark.skipif(sys.platform != "win32", reason="API WNet de Windows")
def test_windows_connect_missing_share_gives_clear_error():
    with pytest.raises(network.NetworkError):
        network.connect(network.parse_address(r"\\127.0.0.1\archivision_partage_absent"), remember=False)


# ---------------------------------------------------------------- dossiers suivis
@pytest.fixture()
def watched(con, admin, sample_video, tmp_path):
    folder = tmp_path / "Archives JT"
    (folder / "2016").mkdir(parents=True)
    shutil.copy(sample_video, folder / "2016" / "sujet1.mp4")
    adm = AdminService(con, admin)
    coll = adm.create_collection("JT")
    lib = LibraryService(con, admin)
    ws = WatchService(con, admin)
    options = {"analyze_voices": False, "analyze_ocr": True}
    ws.add(folder, coll, {"project": "Journal", "location": "Djibouti", "shot_date": "2016-01-01"}, options)
    lib.import_files(lib.scan(folder), coll, {"project": "Journal"}, analyze_ocr=False)
    return {"folder": folder, "coll": coll, "lib": lib, "ws": ws, "sample": sample_video}


def _new_copy(src, dst):
    shutil.copy(src, dst)
    with open(dst, "ab") as f:                       # empreinte différente : ce n'est pas un doublon
        f.write(dst.name.encode())
    return dst


def test_watch_detects_and_imports_new_videos(con, admin, watched):
    ws, folder = watched["ws"], watched["folder"]
    assert ws.scan().new == []                                         # rien de nouveau juste après l'import
    a = _new_copy(watched["sample"], folder / "2016" / "sujet2.mp4")
    (folder / "nouveau dossier").mkdir()
    b = _new_copy(watched["sample"], folder / "nouveau dossier" / "sujet3.mov")
    (folder / "notes.txt").write_text("pas une vidéo")
    (folder / "._sujet4.mp4").write_bytes(b"ressource macOS")
    res = ws.scan()
    assert sorted(v.path.name for v in res.new) == ["sujet2.mp4", "sujet3.mov"] and res.unreachable == []
    assert len(res.by_folder()) == 1
    rep = ws.import_new(res.new)
    assert rep.added == 2
    rows = {m["file_name"]: m for m in watched["lib"].list_media()}
    m = watched["lib"].get_media(rows["sujet2.mp4"]["id"])
    assert m["collection_id"] == watched["coll"] and m["project"] == "Journal" and m["location"] == "Djibouti"
    assert m["shot_date"] is None                                      # la date du dossier n'est pas recopiée
    assert m["analyze_ocr"] == 1 and m["analyze_voices"] == 0          # analyses choisies pour le dossier
    assert ws.scan().new == []
    assert {a.name, b.name} <= set(rows)


def test_watch_ignore_remove_duplicates_and_offline(con, admin, watched):
    ws, folder, lib = watched["ws"], watched["folder"], watched["lib"]
    c = _new_copy(watched["sample"], folder / "a_ignorer.mp4")
    ws.ignore(ws.scan().new)
    assert ws.scan().new == []
    lib.import_files([c])                                              # import manuel toujours possible
    assert {m["file_name"] for m in lib.list_media()} >= {"a_ignorer.mp4"}
    lib.remove_media([m["id"] for m in lib.list_media() if m["file_name"] == "a_ignorer.mp4"])
    assert ws.scan().new == []                                         # retirée : pas reproposée
    shutil.copy(watched["sample"], folder / "copie_identique.mp4")     # même contenu qu'une vidéo connue
    res = ws.scan()
    assert [v.path.name for v in res.new] == ["copie_identique.mp4"]
    rep = ws.import_new(res.new)
    assert rep.added == 0 and rep.duplicates == 1
    assert ws.scan().new == []                                         # doublon mémorisé
    shutil.move(str(folder), str(folder.with_name("ailleurs")))        # disque débranché / réseau coupé
    res = ws.scan()
    assert res.new == [] and res.unreachable == [str(folder)]
    actions = [r["action"] for r in AdminService(con, admin).audit_entries()]
    assert "folder.watched" in actions and "folder.ignored" in actions


def test_watch_permissions_and_collection_delete(con, admin, watched):
    adm = AdminService(con, admin)
    role = con.execute("SELECT id FROM roles WHERE name='Consultant'").fetchone()[0]
    adm.create_user("lea", "Consult123", role)
    with pytest.raises(PermissionDenied):
        WatchService(con, login(con, "lea", "Consult123")).scan()
    other = adm.create_collection("Autres")
    adm.delete_collection(watched["coll"], move_to=other)
    assert watched["ws"].list_folders()[0]["collection_id"] == other
    watched["ws"].remove(watched["ws"].list_folders()[0]["id"])
    assert not watched["ws"].has_folders()


# ---------------------------------------------------------------- visages fréquents : vidéos
def test_frequent_face_videos(con, admin, colour_face_video, face_models, test_images, tmp_path):
    import cv2

    from archivision.services.face_cluster_service import FaceClusterService

    img = cv2.flip(cv2.imread(str(test_images["lena"])), 1)
    cv2.imwrite(str(tmp_path / "l.png"), img)
    v2 = tmp_path / "interview.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loop", "1", "-t", "6", "-r", "25", "-i", str(tmp_path / "l.png"),
                    "-vf", "scale=512:512,format=yuv420p", "-c:v", "mpeg4", "-q:v", "2", str(v2)],
                   check=True, capture_output=True)
    adm = AdminService(con, admin)
    secret = adm.create_collection("Confidentiel", restricted=True)
    lib = LibraryService(con, admin)
    lib.import_files([colour_face_video], analyze_faces=True, meta={"shot_date": "2016-05-02"})
    lib.import_files([v2], secret, analyze_faces=True)
    index_all()
    fc = FaceClusterService(con, admin)
    cid = fc.discover(min_faces=3)[0].id
    vids = fc.videos(cid)
    assert {v["file_name"] for v in vids} == {colour_face_video.name, "interview.mp4"}
    first = next(v for v in vids if v["file_name"] == colour_face_video.name)
    assert first["first_ts"] >= 8000 and first["n_faces"] >= 1 and first["best_face"]
    assert first["shot_date"] == "2016-05-02"
    # un Documentaliste ne voit pas la vidéo de la collection restreinte
    role = con.execute("SELECT id FROM roles WHERE name='Documentaliste'").fetchone()[0]
    adm.create_user("doc", "Document123", role)
    doc_vids = FaceClusterService(con, login(con, "doc", "Document123")).videos(cid)
    assert [v["file_name"] for v in doc_vids] == [colour_face_video.name]
    assert jobq.overview(con) == []

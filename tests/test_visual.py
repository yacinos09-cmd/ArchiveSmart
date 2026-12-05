"""Phase 2 : analyse des images (option), recherche visuelle et recherche de personnalités.

La recherche par description utilise ici le moteur de démonstration (couleurs) ; les visages utilisent les
vrais modèles YuNet + SFace (vendor/models, téléchargés par la CI) et l'image de test classique d'OpenCV.
"""
import threading
from pathlib import Path

import numpy as np
import pytest

from archivision.config import db_path
from archivision.indexing import jobs as jobq
from archivision.indexing.supervisor import run_indexer
from archivision.services.admin_service import AdminService
from archivision.services.auth_service import login
from archivision.services.library_service import LibraryService
from archivision.services.person_service import PersonService
from archivision.services.search_service import SearchService, parse_query

def index_all():
    run_indexer(str(db_path()), threading.Event(), once=True)


def test_parse_visual_and_person_queries():
    assert parse_query("voir: port bateau").mode == "visual"
    assert parse_query("dit:budget").mode == "speech"
    pq = parse_query('personne:"Ministre X" budget')
    assert pq.filters["person"] == "Ministre X" and pq.words == ["budget"] and pq.mode == "all"


def test_visual_analysis_is_optional(con, admin, sample_video):
    lib = LibraryService(con, admin)
    lib.import_files(lib.scan(sample_video.parent))                 # options non cochées
    assert "visual" not in {r["step"] for r in con.execute("SELECT step FROM jobs")}
    index_all()
    assert con.execute("SELECT COUNT(*) FROM frame_vectors").fetchone()[0] == 0


def test_scenes_and_faces_end_to_end(con, admin, colour_face_video, face_models, fake_vision, test_images,
                                     tmp_path):
    import cv2

    lib = LibraryService(con, admin)
    rep = lib.import_files([colour_face_video], analyze_scenes=True, analyze_faces=True)
    assert rep.added == 1
    index_all()
    media = lib.list_media()[0]
    assert media["status"] == "indexed", jobq.overview(con)

    # --- vecteurs d'images : plans fixes dédupliqués, mais chaque segment représenté
    ts = [r[0] for r in con.execute("SELECT ts_ms FROM frame_vectors ORDER BY ts_ms")]
    assert ts and ts[0] == 0 and any(4000 <= t < 8000 for t in ts) and any(t >= 8000 for t in ts)
    assert len(ts) < 6                                                 # 6 images analysées, plans fixes fusionnés

    search = SearchService(con, admin)
    hits = search.search("voir: bleu")
    assert hits and hits[0].kind == "image" and 4000 <= hits[0].start_ms < 8000, hits
    thumb = cv2.imread(hits[0].thumb)                                  # vignette du plan bleu, pas du rouge
    assert thumb is not None and np.argmax(thumb.reshape(-1, 3).mean(0)) == 0          # BGR : bleu
    assert all(h.kind == "image" for h in hits)
    assert search.search("dit: bleu") == []                            # rien de dit sur le bleu
    assert any(h.kind in ("image", "parole + image") for h in search.search("rouge"))

    # --- visages : détectés seulement dans le dernier segment
    faces = con.execute("SELECT ts_ms, score FROM faces ORDER BY ts_ms").fetchall()
    assert faces and all(f["ts_ms"] >= 8000 for f in faces), [tuple(f) for f in faces]

    # --- personnalité : photo de référence différente (miroir + recadrage) de la même personne
    ref = tmp_path / "référence é.jpg"                                 # nom avec accents (Windows)
    img = cv2.imread(str(test_images["lena"]))
    ok, buf = cv2.imencode(".jpg", cv2.flip(img, 1)[40:480, 60:470])
    buf.tofile(str(ref))
    ps = PersonService(con, admin)
    pid = ps.create("Personne test", "Image de référence OpenCV")
    ps.add_photo(pid, ref)
    with pytest.raises(ValueError, match="Aucun visage"):
        ps.add_photo(pid, test_images["baboon"])
    hits = ps.search(pid)
    assert len(hits) == 1 and hits[0].start_ms >= 8000 and hits[0].score > 0.6, hits
    crop = ps.face_crop(hits[0].face_id)
    assert crop and crop.stat().st_size > 500

    # même recherche depuis la barre unifiée, et marqueurs du lecteur
    bar = search.search('personne:"Personne test"')
    assert bar and bar[0].kind == "personne" and bar[0].start_ms >= 8000
    assert search.occurrences(media["id"], "personne:Personne") == [(bar[0].start_ms, bar[0].end_ms)]
    assert search.search("personne:Inconnu") == [] and "Aucune personnalité" in search.notes[0]

    # --- droits : un Consultant ne peut ni gérer ni chercher une personnalité
    adm = AdminService(con, admin)
    consultant = con.execute("SELECT id FROM roles WHERE name='Consultant'").fetchone()[0]
    adm.create_user("lea", "Consult123", consultant)
    lea = login(con, "lea", "Consult123")
    from archivision.services.authorization import PermissionDenied
    with pytest.raises(PermissionDenied):
        PersonService(con, lea).search(pid)
    s = SearchService(con, lea)
    assert s.search("personne:Personne") == [] and "rôle" in s.notes[0]
    assert s.search("voir: bleu")                                      # la recherche visuelle reste ouverte

    # --- collection restreinte : les apparitions disparaissent pour qui n'y a pas accès
    secret = adm.create_collection("Confidentiel", restricted=True)
    lib.update_metadata(media["id"], {"collection_id": secret})
    archiviste = con.execute("SELECT id FROM roles WHERE name='Archiviste'").fetchone()[0]
    adm.create_user("arch", "Archiv1234", archiviste)
    arch = login(con, "arch", "Archiv1234")
    assert PersonService(con, arch).search(pid) == []
    assert SearchService(con, arch).search("voir: bleu") == []
    actions = [r["action"] for r in adm.audit_entries()]
    assert "person.search" in actions and "person.photo_added" in actions


def test_visual_analysis_requested_later(con, admin, colour_face_video, fake_vision):
    lib = LibraryService(con, admin)
    lib.import_files([colour_face_video])                              # importée sans analyse
    index_all()
    mid = lib.list_media()[0]["id"]
    assert con.execute("SELECT COUNT(*) FROM frame_vectors").fetchone()[0] == 0
    assert lib.request_visual([mid], scenes=True, faces=False) == 1
    assert [r["step"] for r in jobq.overview(con)] == ["visual"]
    index_all()
    assert con.execute("SELECT COUNT(*) FROM frame_vectors").fetchone()[0] > 0
    assert con.execute("SELECT COUNT(*) FROM faces").fetchone()[0] == 0
    assert lib.get_media(mid)["status"] == "indexed" and jobq.overview(con) == []


def test_default_roles_have_face_permissions(con, admin):
    adm = AdminService(con, admin)
    perms = {r["name"]: adm.role_permissions(r["id"]) for r in adm.list_roles()}
    assert {"faces.search", "faces.manage"} <= perms["Archiviste"]
    assert "faces.search" in perms["Documentaliste"] and "faces.manage" not in perms["Documentaliste"]
    assert not perms["Consultant"] & {"faces.search", "faces.manage"}


def test_migration_adds_face_permissions_to_existing_roles(home):
    """Base créée en version 1 (avant la phase 2) : la migration 0002 complète les rôles existants."""
    import sqlite3

    from archivision.infra import db as dbm
    from archivision.services.auth_service import seed_roles

    con = dbm.connect(Path(home) / "v1.db")
    v1 = [m for m in dbm._migration_files() if m[0] == 1][0][2]
    con.executescript("BEGIN;\n" + v1 + "\nPRAGMA user_version=1;\nCOMMIT;")
    import archivision.domain.permissions as perms
    old_roles = {k: (d, p - {"faces.search", "faces.manage"}) for k, (d, p) in perms.DEFAULT_ROLES.items()}
    real = perms.DEFAULT_ROLES
    perms.DEFAULT_ROLES = old_roles
    try:
        import archivision.services.auth_service as auth
        auth.DEFAULT_ROLES = old_roles
        seed_roles(con)
    finally:
        perms.DEFAULT_ROLES = real
        auth.DEFAULT_ROLES = real
    assert dbm.migrate(con) >= 2
    rows = con.execute("SELECT r.name, rp.permission FROM role_permissions rp JOIN roles r ON r.id=rp.role_id "
                       "WHERE rp.permission LIKE 'faces.%'").fetchall()
    assert set(map(tuple, rows)) == {("Archiviste", "faces.search"), ("Archiviste", "faces.manage"),
                                     ("Documentaliste", "faces.search")}
    assert isinstance(con, sqlite3.Connection)


def test_frame_iteration_sizes(colour_face_video):
    from archivision.infra import ffmpeg
    assert ffmpeg.output_size(1920, 1080) == (640, 360)
    assert ffmpeg.output_size(320, 240) == (320, 240)
    frames = list(ffmpeg.iter_frames(colour_face_video, 2, 320, 240))
    assert [t for t, _ in frames] == [0, 2000, 4000, 6000, 8000, 10000]
    assert frames[0][1].shape == (240, 320, 3) and frames[0][1][..., 0].mean() > 200     # rouge
    assert np.argmax(frames[2][1].reshape(-1, 3).mean(0)) == 2                           # bleu

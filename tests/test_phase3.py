"""Phase 3 : texte à l'écran (OCR), intervenants et voix, visages fréquents, gestion des collections."""
import subprocess
import threading

import numpy as np
import pytest

from archivision.config import db_path
from archivision.indexing import jobs as jobq
from archivision.indexing.supervisor import run_indexer
from archivision.services.admin_service import AdminService
from archivision.services.auth_service import AuthError, login
from archivision.services.authorization import PermissionDenied
from archivision.services.library_service import LibraryService
from archivision.services.person_service import PersonService
from archivision.services.search_service import SearchService, parse_query


def index_all():
    run_indexer(str(db_path()), threading.Event(), once=True)


# ---------------------------------------------------------------- texte à l'écran
def test_parse_screen_prefix():
    assert parse_query("texte: ministre").mode == "screen"
    assert parse_query("écran:port").mode == "screen"


def test_ocr_reads_banners_and_search(con, admin, banner_video, ocr_models):
    lib = LibraryService(con, admin)
    lib.import_files([banner_video], analyze_ocr=True)
    assert "visual" in {r["step"] for r in con.execute("SELECT step FROM jobs")}
    index_all()
    mid = lib.list_media()[0]["id"]
    assert lib.get_media(mid)["status"] == "indexed", jobq.overview(con)
    rows = [dict(r) for r in con.execute("SELECT start_ms, end_ms, text, norm, y FROM screen_text ORDER BY start_ms")]
    texts = " | ".join(r["text"] for r in rows)
    minister = [r for r in rows if "ministre" in r["norm"]]
    port = [r for r in rows if "djibouti" in r["norm"] and "port" in r["norm"]]
    assert minister and port, texts
    assert minister[0]["start_ms"] == 0 and 4000 <= minister[0]["end_ms"] <= 8000, rows   # un seul bandeau suivi
    assert port[0]["start_ms"] >= 4000 and minister[0]["y"] > 0.7, rows                  # bandeau en bas d'image
    assert con.execute("SELECT COUNT(*) FROM frame_vectors").fetchone()[0] == 0          # options indépendantes

    s = SearchService(con, admin)
    hits = s.search("santé")                                    # accent dans la requête, pas à l'écran
    assert hits and hits[0].kind == "texte à l'écran" and hits[0].start_ms == 0, hits
    hits = s.search("texte: port djibouti")
    assert len(hits) == 1 and hits[0].start_ms >= 4000
    assert s.search("texte: inexistant") == []
    assert s.search('dit: "ministre"') == []                    # rien de dit : ce n'est que du texte affiché
    assert s.occurrences(mid, "texte:ministre")[0][0] == 0


def test_screen_text_tracker_merges_noisy_reads():
    from archivision.ai.ocr import ScreenTextTracker, TextLine, normalize

    t = ScreenTextTracker(every_ms=4000)
    box = (0.05, 0.8, 0.6, 0.05)
    t.add(0, [TextLine("Ahmed Hassan, Ministre", 0.9, box)])
    t.add(4000, [TextLine("Ahmed Hasan, Ministre", 0.8, box)])       # lecture légèrement différente
    t.add(8000, [])
    t.add(12000, [TextLine("Autre sujet", 0.9, box)])
    out = t.finish()
    assert [(o["start"], o["end"], o["text"]) for o in out] == [(0, 8000, "Ahmed Hassan, Ministre"),
                                                                (12000, 16000, "Autre sujet")]
    assert normalize("DJIB0UTI2016 Santé") == "djibouti 2016 sante"


# ---------------------------------------------------------------- voix
def test_voices_speakers_and_person_voice_search(con, admin, dialogue_video, voice_model, voice_wavs):
    lib = LibraryService(con, admin)
    lib.import_files([dialogue_video], analyze_voices=True)
    index_all()
    mid = lib.list_media()[0]["id"]
    assert lib.get_media(mid)["status"] == "indexed", jobq.overview(con)
    speakers = [r[0] for r in con.execute(
        "SELECT sv.speaker FROM segment_voices sv JOIN transcript_segments s ON s.id=sv.segment_id ORDER BY s.start_ms")]
    assert speakers == [1, 2, 2, 1], speakers

    ps = PersonService(con, admin)
    pid = ps.create("Lei Jun")
    ps.add_voice_file(pid, voice_wavs["leijun-sr-2"])           # enregistrement différent de ceux de la vidéo
    hits = ps.search(pid)
    assert [(h.source, h.start_ms) for h in hits] == [("voix", 0), ("voix", 15000)], hits
    assert ps.speaker_names(mid) == {1: ("Lei Jun", pytest.approx(ps.speaker_names(mid)[1][1]))}

    bar = SearchService(con, admin).search('personne:"Lei Jun"')
    assert {h.start_ms for h in bar} == {0, 15000} and all("voix" in h.snippet for h in bar)
    # « Cette voix est celle de… » depuis le lecteur : intervenant 2 -> nouvelle fiche
    other = ps.create("Fang Jun")
    ps.add_voice_from_speaker(other, mid, 2)
    assert [h.start_ms for h in ps.search(other)] == [5000]
    with pytest.raises(ValueError):
        ps.add_voice_from_speaker(other, mid, 9)
    actions = [r["action"] for r in AdminService(con, admin).audit_entries()]
    assert "person.voice_added" in actions


def test_voices_requested_later_and_optional(con, admin, sample_video):
    lib = LibraryService(con, admin)
    lib.import_files([sample_video])
    assert "voices" not in {r["step"] for r in con.execute("SELECT step FROM jobs")}
    index_all()
    mid = lib.list_media()[0]["id"]
    assert lib.request_visual([mid], scenes=False, faces=False, voices=True) == 1
    assert [r["step"] for r in jobq.overview(con)] == ["voices"]


def test_cluster_speakers_unit():
    from archivision.ai.voice import cluster_speakers

    rng = np.random.default_rng(0)
    a, b = rng.normal(size=64), rng.normal(size=64)
    vecs = np.stack([a + rng.normal(scale=0.3, size=64) for _ in range(3)]
                    + [b + rng.normal(scale=0.3, size=64) for _ in range(2)] + [a])
    labels = cluster_speakers(vecs, np.array([5, 5, 0.6, 5, 4, 3.0]), 0.45)
    assert list(labels) == [0, 0, 0, 1, 1, 0]


# ---------------------------------------------------------------- visages fréquents
def test_frequent_faces_discover_ignore_and_name(con, admin, colour_face_video, face_models, test_images, tmp_path):
    import cv2

    from archivision.services.face_cluster_service import FaceClusterService

    # deuxième vidéo : même personne (image miroir), 6 s
    img = cv2.flip(cv2.imread(str(test_images["lena"])), 1)
    cv2.imwrite(str(tmp_path / "l.png"), img)
    v2 = tmp_path / "interview.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loop", "1", "-t", "6", "-r", "25", "-i", str(tmp_path / "l.png"),
                    "-vf", "scale=512:512,format=yuv420p", "-c:v", "mpeg4", "-q:v", "2", str(v2)],
                   check=True, capture_output=True)
    lib = LibraryService(con, admin)
    lib.import_files([colour_face_video, v2], analyze_faces=True)
    index_all()
    fc = FaceClusterService(con, admin)
    clusters = fc.discover(min_faces=3)
    assert len(clusters) == 1 and clusters[0].n_videos == 2, clusters
    fc.ignore_cluster(clusters[0].id)
    assert fc.discover(min_faces=3) == []                      # groupe écarté : plus proposé
    con.execute("DELETE FROM face_ignored")
    cid = fc.discover(min_faces=3)[0].id
    pid = fc.name_cluster(cid, new_name="Invitée inconnue")
    ps = PersonService(con, admin)
    assert len(ps.photos(pid)) >= 2
    assert len({h.media_id for h in ps.search(pid)}) == 2      # retrouvée dans les deux vidéos
    assert fc.discover(min_faces=3) == []                      # désormais connue
    # un Documentaliste peut consulter mais pas nommer
    adm = AdminService(con, admin)
    doc = con.execute("SELECT id FROM roles WHERE name='Documentaliste'").fetchone()[0]
    adm.create_user("doc", "Document123", doc)
    with pytest.raises(PermissionDenied):
        FaceClusterService(con, login(con, "doc", "Document123")).discover()


# ---------------------------------------------------------------- collections
def test_rename_and_delete_collections(con, admin, sample_video):
    adm = AdminService(con, admin)
    a = adm.create_collection("JT 2015")
    b = adm.create_collection("Archives sensibles", restricted=True)
    lib = LibraryService(con, admin)
    lib.import_files([sample_video], collection_id=a)
    mid = lib.list_media()[0]["id"]
    adm.rename_collection(a, "Journal télévisé 2015")
    assert {c["name"] for c in adm.list_collections()} == {"Journal télévisé 2015", "Archives sensibles"}
    with pytest.raises(AuthError):
        adm.rename_collection(a, "Archives sensibles")          # nom déjà pris
    with pytest.raises(AuthError):
        adm.delete_collection(a, move_to=a)
    assert adm.delete_collection(a, move_to=b) == 1
    assert lib.get_media(mid)["collection_id"] == b             # la vidéo est conservée et déplacée
    assert adm.delete_collection(b) == 1
    assert lib.get_media(mid)["collection_id"] is None
    assert adm.list_collections() == []
    actions = [r["action"] for r in adm.audit_entries()]
    assert "collection.renamed" in actions and actions.count("collection.deleted") == 2
    # un Archiviste ne gère pas les collections
    arch = con.execute("SELECT id FROM roles WHERE name='Archiviste'").fetchone()[0]
    adm.create_user("arch", "Archiv1234", arch)
    c = adm.create_collection("Test")
    with pytest.raises(PermissionDenied):
        AdminService(con, login(con, "arch", "Archiv1234")).delete_collection(c)


def test_ocr_reading_order():
    from archivision.ai.ocr import TextLine, reading_order

    lines = [TextLine("2016", 0.9, (0.6, 0.305, 0.2, 0.1)), TextLine("ARCHIVES", 0.9, (0.1, 0.30, 0.4, 0.1)),
             TextLine("Bas", 0.9, (0.0, 0.8, 0.2, 0.05))]
    assert [t.text for t in reading_order(lines)] == ["ARCHIVES", "2016", "Bas"]

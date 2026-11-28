import threading


from archivision.config import db_path
from archivision.indexing import jobs as jobq
from archivision.indexing.supervisor import run_indexer
from archivision.services.admin_service import AdminService
from archivision.services.auth_service import login
from archivision.services.export_service import ExportService
from archivision.services.library_service import LibraryService
from archivision.services.search_service import SearchService, parse_query


def index_all():
    run_indexer(str(db_path()), threading.Event(), once=True)


def test_parse_query():
    pq = parse_query('"budget de l\'année" port -navire projet:"JT 2019" date:2015..2018 voir: hôpital')
    assert pq.phrases == ["budget de l'année"]
    assert pq.words == ["port", "hôpital"]
    assert pq.excluded == ["navire"]
    assert pq.filters == {"project": "JT 2019", "date": "2015..2018"}


def test_import_index_search_export(con, admin, sample_video, tmp_path):
    lib = LibraryService(con, admin)
    files = lib.scan(sample_video.parent)
    rep = lib.import_files(files, meta={"project": "JT 2019", "location": "Djibouti"})
    assert rep.added == 1
    assert lib.import_files(files).duplicates == 1           # même fichier : ignoré

    index_all()
    media = lib.list_media()[0]
    assert media["status"] == "indexed", jobq.overview(con)
    assert 11_000 < media["duration_ms"] < 13_000
    assert media["width"] == 320 and media["audio_tracks"] == 1
    assert lib.thumbnails(media["id"])
    segs = lib.segments(media["id"])
    assert segs and segs[0]["start_ms"] == 0

    search = SearchService(con, admin)
    hits = search.search("hôpital enfants")
    assert hits and hits[0].kind == "parole" and hits[0].start_ms == 10_000
    assert "<b>" in hits[0].snippet
    assert search.search("hopital")                           # accents ignorés
    assert search.search('"nouveau navire"')[0].start_ms == 5_000
    assert search.search("port projet:JT")
    assert not search.search("port projet:Autre")
    assert search.search("Djibouti")[0].kind == "métadonnées"  # trouvé via le lieu
    assert search.occurrences(media["id"], "port") == [(5_000, 10_000)]

    # correction d'une transcription -> réindexée immédiatement
    lib.edit_segment(segs[0]["id"], "Discours du ministre sur la sécheresse")
    assert search.search("sécheresse")[0].start_ms == 0
    assert not [h for h in search.search("Bienvenue") if h.start_ms == 0]

    exp = ExportService(con, admin)
    clip = exp.clip(media["id"], 2_000, 6_000, tmp_path / "extrait.mp4")
    assert clip.stat().st_size > 1000
    srt = exp.subtitles(media["id"], tmp_path / "sous-titres.srt").read_text(encoding="utf-8")
    assert "00:00:05,000 --> 00:00:10,000" in srt
    exp.results_csv("port", search.search("port"), tmp_path / "rapport.csv")


def test_collection_acl_filters_search(con, admin, sample_video):
    adm = AdminService(con, admin)
    secret = adm.create_collection("Fonds confidentiel", restricted=True)
    lib = LibraryService(con, admin)
    lib.import_files(lib.scan(sample_video.parent), collection_id=secret)
    index_all()

    archiviste = con.execute("SELECT id FROM roles WHERE name='Archiviste'").fetchone()[0]
    invite = con.execute("SELECT id FROM roles WHERE name='Invité'").fetchone()[0]
    adm.create_user("arch", "Archiv1234", archiviste)
    adm.create_user("guest", "Guest12345", invite)
    arch = login(con, "arch", "Archiv1234")
    guest = login(con, "guest", "Guest12345")

    assert SearchService(con, admin).search("port")
    assert not SearchService(con, arch).search("port")      # collection restreinte
    adm.set_acl(secret, "read", role_id=archiviste)
    assert SearchService(con, arch).search("port")
    assert not SearchService(con, guest).search("port")
    adm.set_acl(secret, "read", user_id=guest.user_id)        # accès nominatif
    assert SearchService(con, guest).search("port")
    adm.set_acl(secret, "none", user_id=guest.user_id)
    assert not SearchService(con, guest).search("port")

    # vidéo sensible : masquée sans media.view_sensitive
    mid = LibraryService(con, admin).list_media()[0]["id"]
    LibraryService(con, admin).update_metadata(mid, {"sensitive": 1})
    adm.set_acl(secret, "read", user_id=guest.user_id)
    assert not SearchService(con, guest).search("port")
    assert SearchService(con, arch).search("port")           # l'archiviste a media.view_sensitive


def test_missing_file_marks_media(con, admin, sample_video, tmp_path):
    import shutil
    copy = tmp_path / "copie" / "a_supprimer.mp4"
    copy.parent.mkdir()
    shutil.copy(sample_video, copy)
    with open(copy, "ab") as f:
        f.write(b"\0" * 10)                                   # empreinte différente
    lib = LibraryService(con, admin)
    lib.import_files([copy])
    copy.unlink()
    index_all()
    m = lib.list_media()[0]
    assert m["status"] == "missing"
    job = con.execute("SELECT * FROM jobs WHERE media_id=? AND step='probe'", (m["id"],)).fetchone()
    assert job["status"] == "error" and "introuvable" in job["error"]


def test_queue_shows_one_row_per_video(con, admin, sample_video):
    lib = LibraryService(con, admin)
    lib.import_files(lib.scan(sample_video.parent))
    rows = jobq.overview(con)
    assert len(rows) == 1 and rows[0]["step"] == "probe"      # 4 étapes en base, 1 ligne affichée
    assert jobq.video_counts(con) == {"queued": 1}
    # une transcription en erreur bloque la finalisation : toujours une seule ligne, en erreur
    con.execute("UPDATE jobs SET status='done' WHERE step IN ('probe','thumbs')")
    con.execute("UPDATE jobs SET status='error', error='x' WHERE step='transcribe'")
    rows = jobq.overview(con)
    assert [(r["step"], r["status"]) for r in rows] == [("transcribe", "error")]
    assert jobq.video_counts(con) == {"error": 1}
    jobq.retry_errors(con)
    index_all()
    assert jobq.overview(con) == [] and lib.list_media()[0]["status"] == "indexed"

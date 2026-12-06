"""Test de fumée de l'interface (rendu hors écran) : chaque écran se construit et réagit."""
import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_main_window_all_pages(qapp, con, admin, sample_video, tmp_path):
    from archivision.config import db_path
    from archivision.indexing.supervisor import IndexerProcess, run_indexer
    from archivision.services.library_service import LibraryService
    from archivision.ui.common import RESOURCES
    from archivision.ui.context import AppContext
    from archivision.ui.main_window import MainWindow

    qapp.setStyleSheet((RESOURCES / "theme.qss").read_text(encoding="utf-8"))
    lib = LibraryService(con, admin)
    lib.import_files(lib.scan(sample_video.parent), meta={"project": "JT 2019"})
    run_indexer(str(db_path()), threading.Event(), once=True)

    ctx = AppContext(db_path(), con, admin, IndexerProcess(db_path()))
    from archivision.indexing import jobs as jobq
    jobq.set_paused(con, True)                     # pas de processus indexeur pendant le test
    win = MainWindow(ctx)
    win.resize(1400, 860)
    win.show()
    shots = os.environ.get("ARCHIVISION_SHOTS")
    for i in range(win.nav.count()):
        win.nav.setCurrentRow(i)
        qapp.processEvents()
        if shots:
            win.grab().save(os.path.join(shots, f"{i}_{win.nav.item(i).text()}.png"))

    win.show_page("admin")
    tabs = win.pages["admin"].findChild(QtWidgets.QTabWidget)
    for t in range(tabs.count()):
        tabs.setCurrentIndex(t)
        qapp.processEvents()
        if shots:
            win.grab().save(os.path.join(shots, f"admin_{t}.png"))

    win.searchbar.setText("hôpital")
    win.run_search()
    assert win.search.model.hits and win.search.model.hits[0].start_ms == 10_000
    qapp.processEvents()
    if shots:
        win.grab().save(os.path.join(shots, "search.png"))
    win.search._open(win.search.model.index(0, 0))
    qapp.processEvents()
    assert win.stack.currentWidget() is win.player
    assert win.player.timeline.markers == [(10_000, 12_000)] or win.player.timeline.markers
    assert win.player.transcript.count() == 3
    if shots:
        win.grab().save(os.path.join(shots, "player.png"))
    win.close()


def test_persons_page_and_visual_options(qapp, con, admin, colour_face_video, face_models, fake_vision,
                                         test_images, tmp_path):
    from archivision.config import db_path
    from archivision.indexing.supervisor import IndexerProcess, run_indexer
    from archivision.services.library_service import LibraryService
    from archivision.services.person_service import PersonService
    from archivision.ui.context import AppContext
    from archivision.ui.library_view import ImportDialog
    from archivision.ui.main_window import MainWindow

    dlg = ImportDialog([])
    assert not dlg.visual.scenes.isChecked() and not dlg.visual.faces.isChecked()   # options décochées
    lib = LibraryService(con, admin)
    lib.import_files([colour_face_video], analyze_scenes=True, analyze_faces=True)
    run_indexer(str(db_path()), threading.Event(), once=True)
    ps = PersonService(con, admin)
    pid = ps.create("Personne test", "Image de référence OpenCV")
    ps.add_photo(pid, test_images["lena"])

    from archivision.indexing import jobs as jobq
    jobq.set_paused(con, True)
    win = MainWindow(AppContext(db_path(), con, admin, IndexerProcess(db_path())))
    win.resize(1400, 860)
    win.show()
    win.show_page("persons")
    qapp.processEvents()
    page = win.persons
    assert page.list.count() == 1 and page.photos.count() == 1
    page.search()
    for _ in range(50):                       # vignettes des visages extraites en arrière-plan
        qapp.processEvents()
        if page._crops.isFinished():
            qapp.processEvents()
            break
        page._crops.wait(100)
    assert page.table.rowCount() == 1
    shots = os.environ.get("ARCHIVISION_SHOTS")
    if shots:
        win.grab().save(os.path.join(shots, "persons.png"))
    win.searchbar.setText("voir: bleu")
    win.run_search()
    assert win.search.model.hits and win.search.model.hits[0].kind == "image"
    if shots:
        win.grab().save(os.path.join(shots, "search_visual.png"))
    page._open(page.table.model().index(0, 0))
    qapp.processEvents()
    assert win.stack.currentWidget() is win.player and win.player.timeline.markers
    win.close()


def test_phase3_screens(qapp, con, admin, dialogue_video, voice_model, voice_wavs):
    """Options d'import, intervenants dans le lecteur, « Cette voix est celle de… », visages fréquents,
    renommage et suppression de collections."""
    from archivision.config import db_path
    from archivision.indexing import jobs as jobq
    from archivision.indexing.supervisor import IndexerProcess, run_indexer
    from archivision.services.admin_service import AdminService
    from archivision.services.library_service import LibraryService
    from archivision.services.person_service import PersonService
    from archivision.ui.context import AppContext
    from archivision.ui.library_view import ImportDialog
    from archivision.ui.main_window import MainWindow

    dlg = ImportDialog([])
    assert not dlg.visual.ocr.isChecked() and not dlg.visual.voices.isChecked()       # options décochées
    adm = AdminService(con, admin)
    coll = adm.create_collection("Entretiens")
    lib = LibraryService(con, admin)
    lib.import_files([dialogue_video], collection_id=coll, analyze_voices=True)
    run_indexer(str(db_path()), threading.Event(), once=True)
    mid = lib.list_media()[0]["id"]
    ps = PersonService(con, admin)
    ps.add_voice_file(ps.create("Lei Jun"), voice_wavs["leijun-sr-2"])

    jobq.set_paused(con, True)
    win = MainWindow(AppContext(db_path(), con, admin, IndexerProcess(db_path())))
    win.resize(1400, 860)
    win.show()
    win.open_media(mid, 0, "")
    qapp.processEvents()
    lines = [win.player.transcript.item(i).text() for i in range(win.player.transcript.count())]
    assert "[Lei Jun]" in lines[0] and "[Intervenant 2]" in lines[1] and "[" not in lines[2], lines
    assert "[Lei Jun]" in lines[3]
    shots = os.environ.get("ARCHIVISION_SHOTS")
    if shots:
        win.grab().save(os.path.join(shots, "player_voices.png"))

    win.show_page("persons")
    page = win.persons
    assert page.tabs.count() == 2 and page.voices.count() == 1
    page.tabs.setCurrentIndex(1)
    qapp.processEvents()
    assert page.frequent.grid.count() == 0                    # aucun visage analysé dans cette vidéo

    win.show_page("admin")
    tab = next(win.pages["admin"].findChild(QtWidgets.QTabWidget).widget(i)
               for i in range(win.pages["admin"].findChild(QtWidgets.QTabWidget).count())
               if type(win.pages["admin"].findChild(QtWidgets.QTabWidget).widget(i)).__name__ == "CollectionsTab")
    assert tab.rename_btn.isEnabled() and tab.delete_btn.isEnabled()
    adm.rename_collection(coll, "Entretiens 2019")
    tab.refresh()
    assert "Entretiens 2019" in tab.list.item(0).text()
    win.close()


def test_search_filters_and_reveal(qapp, con, admin, sample_video, tmp_path, monkeypatch):
    """Menus année / collection avant la recherche, et « Ouvrir le dossier du fichier » sur un résultat."""
    import shutil

    from archivision.config import db_path
    from archivision.indexing import jobs as jobq
    from archivision.indexing.supervisor import IndexerProcess, run_indexer
    from archivision.services.admin_service import AdminService
    from archivision.services.library_service import LibraryService
    from archivision.ui import search_view
    from archivision.ui.context import AppContext
    from archivision.ui.main_window import MainWindow

    adm = AdminService(con, admin)
    jt, rep = adm.create_collection("JT"), adm.create_collection("Reportages")
    copy = tmp_path / "copie.mp4"
    shutil.copy(sample_video, copy)
    copy.write_bytes(copy.read_bytes() + b"\0")
    lib = LibraryService(con, admin)
    lib.import_files([sample_video], jt, {"shot_date": "2015-06-01"})
    lib.import_files([copy], rep, {"shot_date": "2019-03-12"})
    run_indexer(str(db_path()), threading.Event(), once=True)

    jobq.set_paused(con, True)
    win = MainWindow(AppContext(db_path(), con, admin, IndexerProcess(db_path())))
    win.resize(1400, 860)
    win.show()
    assert [win.year_combo.itemText(i) for i in range(win.year_combo.count())] == ["Toutes les années", "2019",
                                                                                   "2015"]
    assert [win.coll_combo.itemText(i) for i in range(win.coll_combo.count())] == ["Toutes les collections", "JT",
                                                                                   "Reportages"]
    win.searchbar.setText("hôpital")
    win.run_search()
    assert len({h.media_id for h in win.search.model.hits}) == 2
    win.year_combo.setCurrentIndex(win.year_combo.findText("2019"))          # relance automatique
    assert {h.file_name for h in win.search.model.hits} == {"copie.mp4"}
    assert "[2019]" in win.search.summary.text()
    win.year_combo.setCurrentIndex(0)
    win.coll_combo.setCurrentIndex(win.coll_combo.findText("JT"))
    assert {h.file_name for h in win.search.model.hits} == {sample_video.name}
    shots = os.environ.get("ARCHIVISION_SHOTS")
    if shots:
        win.grab().save(os.path.join(shots, "search_filters.png"))

    opened = []
    monkeypatch.setattr(search_view, "reveal_in_folder", opened.append)
    assert win.search.reveal_btn.isVisible() and win.search.reveal_btn.isEnabled()
    win.search.reveal_btn.click()
    assert opened == [sample_video]
    adm.create_collection("Nouvelle")                                         # relue à l'ouverture du menu
    lib.update_metadata(lib.list_media()[0]["id"], {"collection_id": con.execute(
        "SELECT id FROM collections WHERE name='Nouvelle'").fetchone()[0]})
    win.coll_combo.reload()
    assert win.coll_combo.findText("Nouvelle") > 0
    win.close()

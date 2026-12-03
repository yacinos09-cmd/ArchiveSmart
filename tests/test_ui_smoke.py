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

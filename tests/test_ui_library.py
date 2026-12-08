"""Écran Bibliothèque (hors écran) : arbre Collection › Année › Mois, la liste suit le nœud sélectionné."""
import os
import shutil

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_library_tree_navigation(qapp, con, admin, sample_video, tmp_path):
    from archivision.config import db_path
    from archivision.indexing.supervisor import IndexerProcess
    from archivision.services.admin_service import AdminService
    from archivision.services.library_service import LibraryService
    from archivision.ui.context import AppContext
    from archivision.ui.library_view import LibraryView

    jt = AdminService(con, admin).create_collection("JT")
    lib = LibraryService(con, admin)
    for name, date in [("a", "2016-03-04"), ("b", "2016-11-02"), ("c", "2019-05-01")]:
        f = tmp_path / f"{name}.mp4"
        shutil.copy(sample_video, f)
        with open(f, "ab") as fh:
            fh.write(name.encode())
        lib.import_files([f], jt, {"shot_date": date})
    view = LibraryView(AppContext(db_path(), con, admin, IndexerProcess(db_path())))
    view.resize(1300, 700)
    view.show()
    top = [view.tree.topLevelItem(i).text(0) for i in range(view.tree.topLevelItemCount())]
    assert top == ["Toutes les vidéos", "JT"] and view.model.rowCount() == 3
    view.select_node(jt, 2016, 11)
    qapp.processEvents()
    assert [r["file_name"] for r in view.model.rows] == ["b.mp4"]
    assert view.tree.currentItem().text(0) == "Novembre" and "JT › 2016 › Novembre" in view.count.text()
    view.refresh()                                              # la sélection survit au rafraîchissement
    assert view.tree.currentItem().text(0) == "Novembre" and view.model.rowCount() == 1
    view.tree.setCurrentItem(view.tree.topLevelItem(1))         # clic sur la collection
    assert view.model.rowCount() == 3
    view.filter.setText("b")                                     # le filtre texte s'applique dans la branche
    assert [r["file_name"] for r in view.model.rows] == ["b.mp4"]
    if os.environ.get("ARCHIVISION_SHOTS"):
        view.select_node(jt, 2016, 3)
        view.grab().save(os.path.join(os.environ["ARCHIVISION_SHOTS"], "library_tree.png"))
    view.close()

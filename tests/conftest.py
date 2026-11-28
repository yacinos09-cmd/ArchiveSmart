import subprocess

import pytest


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHIVISION_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("ARCHIVISION_FAKE_ASR", "1")
    return tmp_path


@pytest.fixture()
def con(home):
    from archivision.config import db_path
    from archivision.infra.db import connect, migrate
    from archivision.services.auth_service import seed_roles

    c = connect(db_path())
    migrate(c)
    seed_roles(c)
    yield c
    c.close()


@pytest.fixture()
def admin(con):
    from archivision.services.auth_service import create_first_admin, login

    create_first_admin(con, "admin", "Archives2026!")
    return login(con, "admin", "Archives2026!")


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory):
    """Vidéo de 12 s avec image test et tonalité, générée par FFmpeg."""
    d = tmp_path_factory.mktemp("videos")
    out = d / "reportage_port.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "testsrc=duration=12:size=320x240:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12", "-c:v", "mpeg4", "-q:v", "5", "-c:a", "aac", "-shortest", str(out)], check=True, capture_output=True)
    return out

import subprocess
import urllib.request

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


IMG_URL = "https://raw.githubusercontent.com/opencv/opencv/4.x/samples/data/{}.jpg"


@pytest.fixture(scope="session")
def test_images(tmp_path_factory):
    d = tmp_path_factory.mktemp("img")
    out = {}
    for name in ("lena", "baboon"):
        try:
            urllib.request.urlretrieve(IMG_URL.format(name), d / f"{name}.jpg")
            out[name] = d / f"{name}.jpg"
        except Exception:
            pytest.skip("images de test OpenCV indisponibles (hors ligne)")
    return out


@pytest.fixture(scope="session")
def face_models():
    try:
        from archivision.ai.vision import FaceAnalyzer
        return FaceAnalyzer()
    except Exception as exc:
        pytest.skip(f"modèles visages indisponibles : {exc}")


@pytest.fixture(scope="session")
def colour_face_video(tmp_path_factory, test_images):
    """12 s : rouge (0-4 s), bleu (4-8 s), visage (8-12 s), avec une piste son."""
    out = tmp_path_factory.mktemp("vid") / "rouge_bleu_visage.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-y",
        "-f", "lavfi", "-i", "color=red:s=640x480:d=4:r=25",
        "-f", "lavfi", "-i", "color=blue:s=640x480:d=4:r=25",
        "-loop", "1", "-t", "4", "-r", "25", "-i", str(test_images["lena"]),
        "-f", "lavfi", "-i", "sine=frequency=300:duration=12",
        "-filter_complex",
        "[2:v]scale=480:480,pad=640:480:80:0,setsar=1,format=yuv420p[f];"
        "[0:v]format=yuv420p[a];[1:v]format=yuv420p[b];[a][b][f]concat=n=3:v=1:a=0[v]",
        "-map", "[v]", "-map", "3:a", "-c:v", "mpeg4", "-q:v", "3", "-c:a", "aac", "-shortest", str(out)],
        check=True, capture_output=True)
    return out


@pytest.fixture()
def fake_vision(monkeypatch):
    monkeypatch.setenv("ARCHIVISION_FAKE_VISION", "1")
    import archivision.services.visual_search as vs
    vs._MODELS.pop("embedder", None)
    yield
    vs._MODELS.pop("embedder", None)

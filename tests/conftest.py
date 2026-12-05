import subprocess
import urllib.request

import numpy as np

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


# ---------------------------------------------------------------- phase 3
ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
VOICE_URL = "https://raw.githubusercontent.com/csukuangfj/sr-data/main/{}"


@pytest.fixture(scope="session")
def ocr_models():
    """Modèles PP-OCRv3 dans vendor/models/ppocr-v3 (extraits une fois du paquet PyPI, comme la CI)."""
    import os
    import tempfile

    from archivision.ai import model_files

    d = ROOT / "vendor" / "models" / model_files.OCR_DIR
    if not all((d / f).is_file() for f in model_files.OCR_FILES):
        old = os.environ.get("ARCHIVISION_HOME")
        os.environ["ARCHIVISION_HOME"] = tempfile.mkdtemp()
        try:
            src = model_files.ocr_dir()
        except Exception as exc:
            pytest.skip(f"modèles OCR indisponibles : {exc}")
        finally:
            if old is None:
                os.environ.pop("ARCHIVISION_HOME", None)
            else:
                os.environ["ARCHIVISION_HOME"] = old
        d.mkdir(parents=True, exist_ok=True)
        for f in model_files.OCR_FILES:
            (d / f).write_bytes((src / f).read_bytes())
    return d


@pytest.fixture(scope="session")
def voice_model():
    from archivision.ai import model_files

    dst = ROOT / "vendor" / "models" / model_files.VOICE_MODEL
    if not dst.is_file():
        try:
            model_files._download(model_files.VOICE_URL, dst)
        except Exception as exc:
            pytest.skip(f"modèle de voix indisponible : {exc}")
    return dst


@pytest.fixture(scope="session")
def voice_wavs(tmp_path_factory):
    """Vraies voix de trois personnes (jeu de test de sherpa-onnx, 16 kHz mono)."""
    d = tmp_path_factory.mktemp("voices")
    names = ["enroll/leijun-sr-1.wav", "enroll/leijun-sr-2.wav", "test/leijun-test-sr-1.wav",
             "test/leijun-test-sr-2.wav", "test/fangjun-test-sr-1.wav", "enroll/fangjun-sr-2.wav"]
    out = {}
    for n in names:
        try:
            urllib.request.urlretrieve(VOICE_URL.format(n), d / n.split("/")[1])
        except Exception:
            pytest.skip("enregistrements de test indisponibles (hors ligne)")
        out[n.split("/")[1][:-4]] = d / n.split("/")[1]
    return out


def _banner(path, text, corner=""):
    import cv2

    img = np.full((540, 960, 3), (90, 60, 40), np.uint8)
    cv2.rectangle(img, (0, 430), (960, 500), (255, 255, 255), -1)
    cv2.putText(img, text, (30, 478), cv2.FONT_HERSHEY_DUPLEX, 1.2, (20, 20, 20), 2, cv2.LINE_AA)
    if corner:
        cv2.putText(img, corner, (700, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.imwrite(str(path), img)


@pytest.fixture(scope="session")
def banner_video(tmp_path_factory):
    """12 s : bandeau « Ahmed Hassan, Ministre de la Sante » (0-6 s) puis « PORT DE DJIBOUTI » (6-12 s)."""
    d = tmp_path_factory.mktemp("ocr")
    _banner(d / "a.png", "Ahmed Hassan, Ministre de la Sante", "JT 2016")
    _banner(d / "b.png", "PORT DE DJIBOUTI", "JT 2016")
    out = d / "journal_banderoles.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loop", "1", "-t", "6", "-r", "25", "-i", str(d / "a.png"),
                    "-loop", "1", "-t", "6", "-r", "25", "-i", str(d / "b.png"),
                    "-f", "lavfi", "-i", "sine=frequency=500:duration=12",
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,format=yuv420p[v]",
                    "-map", "[v]", "-map", "2:a", "-c:v", "mpeg4", "-q:v", "2", "-c:a", "aac", "-shortest", str(out)],
                   check=True, capture_output=True)
    return out


@pytest.fixture(scope="session")
def dialogue_video(tmp_path_factory, voice_wavs):
    """20 s de dialogue, 4 blocs de 5 s (= passages de la transcription de démonstration) :
    Lei Jun, Fang Jun, Fang Jun, Lei Jun."""
    d = tmp_path_factory.mktemp("dialogue")
    blocks = [voice_wavs["leijun-test-sr-1"], voice_wavs["fangjun-test-sr-1"], voice_wavs["fangjun-sr-2"],
              voice_wavs["leijun-test-sr-2"]]
    args = ["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "color=gray:s=320x240:d=20:r=25"]
    for b in blocks:
        args += ["-i", str(b)]
    pads = "".join(f"[{i + 1}:a]aresample=16000,apad=whole_dur=5,atrim=0:5[a{i}];" for i in range(4))
    out = d / "entretien.mp4"
    subprocess.run(args + ["-filter_complex", pads + "[a0][a1][a2][a3]concat=n=4:v=0:a=1[a]",
                           "-map", "0:v", "-map", "[a]", "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(out)],
                   check=True, capture_output=True)
    return out

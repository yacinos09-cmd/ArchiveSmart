"""Spécificités macOS : identification des disques par UUID (simulée hors Mac), encodeur VideoToolbox."""
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from archivision.services import library_service as lib


@pytest.fixture()
def fake_mac(monkeypatch):
    if sys.platform == "win32":
        pytest.skip("simulation macOS impossible sous Windows (chemins POSIX)")
    monkeypatch.setattr(sys, "platform", "darwin")
    lib._mac_volume.cache_clear()
    yield
    lib._mac_volume.cache_clear()


def test_external_disk_identified_by_uuid(fake_mac, monkeypatch, tmp_path):
    calls = []

    def fake_run(args, **kw):
        calls.append(args)
        out = plistlib.dumps({"VolumeName": "ARCHIVES_2019", "VolumeUUID": "1B2C-UUID"})
        return subprocess.CompletedProcess(args, 0, out, b"")

    monkeypatch.setattr(lib.subprocess, "run", fake_run)
    monkeypatch.setattr(lib.os.path, "ismount", lambda p: str(p) in (str(tmp_path), "/"))
    video = tmp_path / "JT" / "sujet.mp4"
    video.parent.mkdir()
    video.write_bytes(b"x")
    serial, label, mount = lib.volume_of(video)
    assert (serial, label, mount) == ("UUID:1B2C-UUID", "ARCHIVES_2019", tmp_path.resolve())
    assert calls[0][:3] == ["diskutil", "info", "-plist"]
    lib.volume_of(video)
    assert len(calls) == 1                                   # résultat mis en cache pour l'import en masse


def test_internal_disk_has_fixed_id_and_network_share_falls_back(fake_mac, monkeypatch, tmp_path):
    monkeypatch.setattr(lib.subprocess, "run",
                        lambda args, **kw: subprocess.CompletedProcess(args, 1, b"", b"not a disk"))
    assert lib._mac_volume("/") == ("MAC:ROOT", "Disque interne")
    assert lib._mac_volume("/Volumes/Partage", 7) == ("MNT:/Volumes/Partage", "Partage")


def test_videotoolbox_encoder_is_preferred_when_available(monkeypatch):
    from archivision.infra import ffmpeg

    out = (" V....D h264_videotoolbox    VideoToolbox H.264 Encoder\n"
           " V....D mpeg4                MPEG-4 part 2\n").encode()
    monkeypatch.setattr(ffmpeg, "_run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, b""))
    monkeypatch.setattr(ffmpeg, "binary", lambda name: name)
    ffmpeg.h264_encoder.cache_clear()
    try:
        assert ffmpeg.h264_encoder() == "h264_videotoolbox"
    finally:
        ffmpeg.h264_encoder.cache_clear()


@pytest.mark.skipif(sys.platform != "darwin", reason="vrai Mac uniquement")
def test_real_mac_volume_of_temp_file(tmp_path):
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    serial, label, mount = lib.volume_of(f)
    # disque interne : « / » ou le volume de données APFS (firmlinks /Users, /private/var), identifié par UUID
    assert serial.startswith(("UUID:", "MAC:ROOT")), (serial, label, mount)
    assert f.resolve().is_relative_to(mount)

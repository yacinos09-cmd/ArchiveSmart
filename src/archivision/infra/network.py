"""Partages réseau (SMB : NAS, serveur Windows) désignés par une adresse IP ou un nom.

Adresses acceptées : \\\\192.168.1.20\\Archives\\JT, //192.168.1.20/Archives/JT, smb://192.168.1.20/Archives/JT
ou 192.168.1.20/Archives. Windows accède directement au chemin UNC (identifiants transmis à l'API WNet, jamais
en ligne de commande, et mémorisables dans le Gestionnaire d'identification) ; macOS monte le partage dans
/Volumes (commande « mount volume » d'AppleScript lue sur l'entrée standard, mot de passe hors ligne de commande).
"""
from __future__ import annotations

import ipaddress
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9\-.]{0,252})$")


class NetworkError(Exception):
    pass


@dataclass(frozen=True)
class NetShare:
    host: str
    share: str
    subpath: str = ""          # dossier dans le partage, séparé par « / »

    @property
    def key(self) -> str:
        """Identifiant stable du partage (insensible à la casse, comme SMB)."""
        return f"{self.host.lower()}/{self.share.lower()}"

    @property
    def unc(self) -> str:
        sub = "\\" + self.subpath.replace("/", "\\") if self.subpath else ""
        return f"\\\\{self.host}\\{self.share}{sub}"

    @property
    def url(self) -> str:
        from urllib.parse import quote

        return f"smb://{self.host}/{quote(self.share)}"


def parse_address(text: str) -> NetShare:
    """Analyse l'adresse saisie. Lève NetworkError avec un message clair si elle est incomplète."""
    t = (text or "").strip().strip('"')
    if not t:
        raise NetworkError("Saisissez l'adresse du partage, par exemple \\\\192.168.1.20\\Archives.")
    t = re.sub(r"^(smb|cifs)://", "", t, flags=re.I)
    t = t.replace("\\", "/").lstrip("/")
    if "@" in t.split("/", 1)[0]:
        t = t.split("@", 1)[1]               # « utilisateur@hôte » : l'utilisateur se saisit à part
    parts = [p for p in t.split("/") if p]
    if len(parts) < 2:
        raise NetworkError("Indiquez aussi le nom du dossier partagé : \\\\adresse\\partage "
                           "(par exemple \\\\192.168.1.20\\Archives).")
    host = parts[0]
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not _HOST.match(host):
            raise NetworkError(f"Adresse « {host} » invalide : saisissez une adresse IP (192.168.1.20) ou un "
                               "nom de serveur.") from None
    from urllib.parse import unquote

    return NetShare(host, unquote(parts[1]), "/".join(unquote(p) for p in parts[2:]))


# ---------------------------------------------------------------- Windows
def _win_connect(ns: NetShare, user: str, password: str, remember: bool) -> None:
    import ctypes
    from ctypes import wintypes

    class NETRESOURCEW(ctypes.Structure):
        _fields_ = [("dwScope", wintypes.DWORD), ("dwType", wintypes.DWORD), ("dwDisplayType", wintypes.DWORD),
                    ("dwUsage", wintypes.DWORD), ("lpLocalName", wintypes.LPWSTR),
                    ("lpRemoteName", wintypes.LPWSTR), ("lpComment", wintypes.LPWSTR),
                    ("lpProvider", wintypes.LPWSTR)]

    if user and remember:
        win_save_credential(ns.host, user, password)
    nr = NETRESOURCEW()
    nr.dwType = 1                                         # RESOURCETYPE_DISK
    nr.lpRemoteName = f"\\\\{ns.host}\\{ns.share}"
    mpr = ctypes.WinDLL("mpr")
    mpr.WNetAddConnection2W.argtypes = [ctypes.POINTER(NETRESOURCEW), wintypes.LPCWSTR, wintypes.LPCWSTR,
                                        wintypes.DWORD]
    rc = mpr.WNetAddConnection2W(ctypes.byref(nr), password or None, user or None, 0)
    # 0 : connecté ; 1219 : déjà connecté à ce serveur avec d'autres identifiants (la connexion existante sert)
    if rc not in (0, 1219, 85):
        raise NetworkError(_win_message(rc))


def _win_message(rc: int) -> str:
    known = {5: "Accès refusé : vérifiez les droits de cet utilisateur sur le partage.",
             53: "Serveur introuvable : vérifiez l'adresse IP et que l'ordinateur est sur le même réseau.",
             67: "Nom de partage introuvable sur ce serveur.",
             86: "Mot de passe incorrect.", 1326: "Nom d'utilisateur ou mot de passe incorrect.",
             1203: "Aucun réseau ne répond à cette adresse.", 1231: "Serveur injoignable (réseau ou pare-feu).",
             1909: "Compte verrouillé sur le serveur."}
    return known.get(rc, f"Connexion au partage impossible (erreur Windows {rc}).")


def _cred_struct():
    import ctypes
    from ctypes import wintypes

    class CREDENTIALW(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                    ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                    ("UserName", wintypes.LPWSTR)]
    return CREDENTIALW


def win_save_credential(host: str, user: str, password: str) -> None:
    """Mémorise les identifiants du serveur dans le Gestionnaire d'identification Windows (comme cmdkey /add) :
    le partage se reconnecte seul aux sessions suivantes de ce compte Windows."""
    import ctypes

    CREDENTIALW = _cred_struct()
    blob = password.encode("utf-16-le")
    buf = (ctypes.c_ubyte * max(1, len(blob))).from_buffer_copy(blob or b"\0")
    cred = CREDENTIALW()
    cred.Type = 2                                         # CRED_TYPE_DOMAIN_PASSWORD
    cred.TargetName = host
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = 2                                      # CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = user
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), ctypes.c_uint32]
    if not advapi.CredWriteW(ctypes.byref(cred), 0):
        raise NetworkError(f"Impossible de mémoriser le mot de passe (erreur {ctypes.get_last_error()}).")


def win_credential_user(host: str) -> str | None:
    """Utilisateur mémorisé pour ce serveur (None si aucun)."""
    import ctypes

    CREDENTIALW = _cred_struct()
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    p = ctypes.POINTER(CREDENTIALW)()
    advapi.CredReadW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                 ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
    if not advapi.CredReadW(host, 2, 0, ctypes.byref(p)):
        return None
    try:
        return p.contents.UserName
    finally:
        advapi.CredFree(p)


def win_delete_credential(host: str) -> bool:
    import ctypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredDeleteW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
    return bool(advapi.CredDeleteW(host, 2, 0))


# ---------------------------------------------------------------- macOS
def _applescript_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def mac_mount_script(ns: NetShare, user: str = "", password: str = "") -> str:
    script = f"mount volume {_applescript_str(ns.url)}"
    if user:
        script += f" as user name {_applescript_str(user)}"
        if password:
            script += f" with password {_applescript_str(password)}"
    return script


def parse_mount_table(text: str) -> dict[str, str]:
    """Sortie de `mount` (macOS) -> {point de montage: clé du partage SMB « hôte/partage »}."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    out = {}
    for line in (text or "").splitlines():
        m = re.match(r"^//(?:[^@/]*@)?([^/]+)/(.+?) on (.+?) \((smbfs|cifs)[,)]", line)
        if m:
            from urllib.parse import unquote

            out[m.group(3)] = f"{unquote(m.group(1)).lower()}/{unquote(m.group(2)).lower()}"
    return out


_MOUNTS: dict = {"at": 0.0, "table": {}}


def mac_smb_mounts(max_age: float = 5.0) -> dict[str, str]:
    """Partages SMB montés (table relue au plus toutes les 5 s : appelée pour chaque fichier importé)."""
    import time

    if sys.platform != "darwin":
        return {}
    if time.monotonic() - _MOUNTS["at"] > max_age:
        try:
            text = subprocess.run(["/sbin/mount"], capture_output=True, text=True, timeout=10,
                                  stdin=subprocess.DEVNULL).stdout
        except (OSError, subprocess.SubprocessError):
            text = ""
        _MOUNTS.update(at=time.monotonic(), table=parse_mount_table(text))
    return dict(_MOUNTS["table"])


def mac_mount_point(key: str) -> Path | None:
    for mount, k in mac_smb_mounts(max_age=0).items():
        if k == key:
            return Path(mount)
    return None


def _mac_connect(ns: NetShare, user: str, password: str) -> Path:
    mount = mac_mount_point(ns.key)
    if mount is None:
        try:
            res = subprocess.run(["/usr/bin/osascript", "-"], input=mac_mount_script(ns, user, password),
                                 capture_output=True, text=True, timeout=90)
        except subprocess.TimeoutExpired:
            raise NetworkError("Le serveur ne répond pas (délai dépassé).") from None
        mount = mac_mount_point(ns.key)
        if mount is None:
            err = (res.stderr or "").strip()
            if "-128" in err:
                raise NetworkError("Connexion annulée.")
            raise NetworkError("Connexion au partage impossible : vérifiez l'adresse, le nom d'utilisateur et le "
                               f"mot de passe.\n{err[-300:]}")
    return mount


# ---------------------------------------------------------------- commun
def connect(ns: NetShare, user: str = "", password: str = "", remember: bool = True) -> Path:
    """Connecte le partage et renvoie le chemin local du dossier demandé."""
    if sys.platform == "win32":
        _win_connect(ns, user.strip(), password, remember)
        path = Path(ns.unc)
    elif sys.platform == "darwin":
        path = _mac_connect(ns, user.strip(), password)
        if ns.subpath:
            path = path.joinpath(*ns.subpath.split("/"))
    else:
        raise NetworkError("Montez d'abord le partage avec le système (Linux), puis choisissez son dossier.")
    if not path.is_dir():
        raise NetworkError(f"Partage connecté, mais le dossier « {ns.subpath} » est introuvable.")
    return path


def reachable(host: str, timeout: float = 2.0) -> bool:
    """Le serveur répond-il sur le port SMB (445) ? Évite d'attendre longtemps un serveur éteint."""
    import socket

    try:
        with socket.create_connection((host, 445), timeout=timeout):
            return True
    except OSError:
        return False


def reconnect(serial: str) -> Path | None:
    """Reconnecte un partage déjà utilisé (identifiants mémorisés par le système) d'après l'identifiant de
    volume enregistré : « UNC:\\\\hôte\\partage » (Windows) ou « SMB:hôte/partage » (macOS). Renvoie sa racine."""
    if not serial.startswith(("UNC:", "SMB:")):
        return None
    try:
        ns = parse_address(serial[4:])
        if not reachable(ns.host):
            return None
        if serial.startswith("UNC:") and sys.platform == "win32":
            _win_connect(ns, "", "", False)
            root = Path(f"\\\\{ns.host}\\{ns.share}\\")
            return root if root.exists() else None
        if serial.startswith("SMB:") and sys.platform == "darwin":
            return _mac_connect(ns, "", "")
    except (NetworkError, OSError):
        return None
    return None

"""Visages fréquents : regroupe les visages de la bibliothèque qui ne correspondent à aucune personnalité connue,
pour les nommer en un clic (« cette personne apparaît dans 47 vidéos »)."""
from __future__ import annotations

import shutil
import sqlite3
import uuid
from dataclasses import dataclass

import numpy as np

from ..ai.vision import l2norm
from ..config import Settings, data_root
from ..infra.db import Tx
from .auth_service import AuthError, Session, audit
from .authorization import require, visible_media_sql
from .visual_search import _matrix, _visible


@dataclass
class FaceCluster:
    id: int
    n_faces: int
    n_videos: int
    face_ids: list[int]          # meilleurs visages (les plus proches du centre), pour les vignettes
    first_media: int | None
    first_ts: int


class FaceClusterService:
    def __init__(self, con: sqlite3.Connection, session: Session):
        self.con = con
        self.s = session

    def discover(self, threshold: float = 0.5, min_faces: int = 4, min_videos: int = 1, min_size: float = 0.04,
                 min_score: float = 0.85, max_faces: int = 300_000, progress=None) -> list[FaceCluster]:
        """Regroupe les visages nets (assez grands, détection sûre) qui ne ressemblent à aucune personnalité
        nommée ni à un groupe déjà écarté. Seuil plus strict que la recherche (0,50 contre 0,40) pour éviter de
        mélanger deux personnes. Les groupes sont enregistrés (remplacent le calcul précédent)."""
        require(self.s, "faces.manage")
        ids, mids, ts, vecs = _matrix(self.con, "faces", np.float32)
        if len(ids) == 0:
            self._save([])
            return []
        geo = {r[0]: (r[1], r[2], r[3]) for r in self.con.execute("SELECT id, w, h, score FROM faces")}
        allowed = _visible(self.con, self.s, mids)
        keep = np.array([i for i in range(len(ids)) if int(mids[i]) in allowed
                         and (g := geo.get(int(ids[i]))) and min(g[0], g[1]) >= min_size
                         and (g[2] or 0) >= min_score], dtype=np.int64)
        known = [np.frombuffer(r[0], np.float32) for r in self.con.execute("SELECT vec FROM person_photos")]
        ignored = [np.frombuffer(r[0], np.float32) for r in self.con.execute("SELECT vec FROM face_ignored")]
        face_thr = Settings.load().face_threshold
        if len(keep) and known:
            keep = keep[(vecs[keep] @ np.stack(known).T).max(axis=1) < face_thr]
        keep = keep[:max_faces]
        # 1) regroupement « au plus proche centre », visages les plus sûrs d'abord
        sums: list[np.ndarray] = []
        members: list[list[int]] = []
        for n, i in enumerate(keep):
            v = vecs[i]
            if sums:
                cents = l2norm(np.stack(sums))
                sims = cents @ v
                j = int(np.argmax(sims))
                if sims[j] >= threshold:
                    sums[j] = sums[j] + v
                    members[j].append(int(i))
                    continue
            sums.append(v.copy())
            members.append([int(i)])
            if progress and n % 500 == 0:
                progress(n, len(keep))
        clusters = []
        for s, mem in zip(sums, members):
            if len(mem) < min_faces:
                continue
            cent = l2norm(s)
            if ignored and float((np.stack(ignored) @ cent).max()) >= threshold:
                continue
            videos = {int(mids[i]) for i in mem}
            if len(videos) < min_videos:
                continue
            sims = vecs[mem] @ cent
            clusters.append((cent, mem, sims, videos))
        clusters.sort(key=lambda c: (len(c[3]), len(c[1])), reverse=True)
        return self._save([(c[0], [(int(ids[i]), float(s)) for i, s in zip(c[1], c[2])], len(c[3]),
                            min((int(mids[i]), int(ts[i])) for i in c[1])) for c in clusters])

    def _save(self, clusters) -> list[FaceCluster]:
        with Tx(self.con):
            self.con.execute("DELETE FROM face_clusters")
            for cent, mem, n_videos, (first_media, _first_ts) in clusters:
                cid = self.con.execute("INSERT INTO face_clusters(centroid, n_faces, n_videos, first_seen) "
                                       "VALUES (?,?,?,?)", (cent.astype(np.float32).tobytes(), len(mem), n_videos,
                                                             first_media)).lastrowid
                self.con.executemany("INSERT INTO face_cluster_members(cluster_id, face_id, sim) VALUES (?,?,?)",
                                     [(cid, f, s) for f, s in mem])
            audit(self.con, self.s, "faces.discover", None, f"{len(clusters)} groupe(s)")
        return self.list_clusters()

    def list_clusters(self) -> list[FaceCluster]:
        require(self.s, "faces.search")
        out = []
        for c in self.con.execute("SELECT * FROM face_clusters ORDER BY n_videos DESC, n_faces DESC"):
            best = self.con.execute(
                """SELECT f.id, f.media_id, f.ts_ms FROM face_cluster_members cm JOIN faces f ON f.id = cm.face_id
                   WHERE cm.cluster_id=? ORDER BY cm.sim DESC LIMIT 40""", (c["id"],)).fetchall()
            if not best:
                continue
            seen, faces = set(), []
            for f in best:                                    # vignettes de vidéos différentes si possible
                if f["media_id"] not in seen:
                    faces.append(f["id"])
                    seen.add(f["media_id"])
            faces += [f["id"] for f in best if f["id"] not in faces]
            first = self.con.execute(
                """SELECT f.media_id, MIN(f.ts_ms) FROM face_cluster_members cm JOIN faces f ON f.id = cm.face_id
                   WHERE cm.cluster_id=? AND f.media_id=?""", (c["id"], c["first_seen"])).fetchone()
            out.append(FaceCluster(c["id"], c["n_faces"], c["n_videos"], faces[:6], first[0], first[1] or 0))
        return out

    def members(self, cluster_id: int) -> list[sqlite3.Row]:
        require(self.s, "faces.search")
        return self.con.execute(
            """SELECT f.id, f.media_id, f.ts_ms, cm.sim FROM face_cluster_members cm JOIN faces f ON f.id = cm.face_id
               WHERE cm.cluster_id=? ORDER BY f.media_id, f.ts_ms""", (cluster_id,)).fetchall()

    def videos(self, cluster_id: int) -> list[sqlite3.Row]:
        """Vidéos où apparaît ce visage (celles que l'utilisateur peut voir) : nombre d'images, première et
        dernière apparition, ressemblance moyenne au groupe. Les plus nombreuses apparitions d'abord."""
        require(self.s, "faces.search")
        acl, args = visible_media_sql(self.con, self.s, "m")
        return self.con.execute(
            f"""SELECT m.id AS media_id, COALESCE(m.title, m.file_name) AS title, m.file_name, m.shot_date,
                       c.name AS collection_name, COUNT(*) AS n_faces, MIN(f.ts_ms) AS first_ts,
                       MAX(f.ts_ms) AS last_ts, AVG(cm.sim) AS sim,
                       (SELECT f2.id FROM face_cluster_members cm2 JOIN faces f2 ON f2.id = cm2.face_id
                        WHERE cm2.cluster_id = cm.cluster_id AND f2.media_id = m.id
                        ORDER BY cm2.sim DESC LIMIT 1) AS best_face
                FROM face_cluster_members cm JOIN faces f ON f.id = cm.face_id JOIN media m ON m.id = f.media_id
                LEFT JOIN collections c ON c.id = m.collection_id
                WHERE cm.cluster_id = ? AND {acl}
                GROUP BY m.id ORDER BY n_faces DESC, m.shot_date, m.id""", (cluster_id, *args)).fetchall()

    def name_cluster(self, cluster_id: int, person_id: int | None = None, new_name: str = "",
                     n_photos: int = 3) -> int:
        """Nomme un groupe : crée la personnalité (ou complète une fiche existante) avec les meilleurs visages
        du groupe comme photos de référence. Ses apparitions sont ensuite trouvées par la recherche habituelle."""
        from .person_service import PersonService

        require(self.s, "faces.manage")
        cl = next((c for c in self.list_clusters() if c.id == cluster_id), None)
        if cl is None:
            raise AuthError("Ce groupe n'existe plus : relancez la recherche des visages fréquents.")
        ps = PersonService(self.con, self.s)
        if person_id is None:
            person_id = ps.create(new_name, "Créée depuis les visages fréquents")
        folder = data_root() / "persons" / str(person_id)
        folder.mkdir(parents=True, exist_ok=True)
        added = 0
        for fid in cl.face_ids[:n_photos]:
            crop = ps.face_crop(fid)
            vec = self.con.execute("SELECT vec FROM faces WHERE id=?", (fid,)).fetchone()
            if crop is None or vec is None:
                continue
            dst = folder / f"{uuid.uuid4().hex[:12]}.jpg"
            shutil.copyfile(crop, dst)
            with Tx(self.con):
                self.con.execute("INSERT INTO person_photos(person_id, path, vec) VALUES (?,?,?)",
                                 (person_id, str(dst), vec[0]))
            added += 1
        if not added:
            raise AuthError("Impossible d'extraire les visages de ce groupe (vidéos hors ligne ?).")
        name = self.con.execute("SELECT name FROM persons WHERE id=?", (person_id,)).fetchone()[0]
        with Tx(self.con):
            self.con.execute("DELETE FROM face_clusters WHERE id=?", (cluster_id,))
            audit(self.con, self.s, "faces.named", name, f"groupe de {cl.n_faces} visage(s), {cl.n_videos} vidéo(s)")
        return person_id

    def ignore_cluster(self, cluster_id: int) -> None:
        """Écarte un groupe (figurant, foule…) : il ne sera plus proposé."""
        require(self.s, "faces.manage")
        row = self.con.execute("SELECT centroid, n_faces FROM face_clusters WHERE id=?", (cluster_id,)).fetchone()
        if row is None:
            return
        with Tx(self.con):
            self.con.execute("INSERT INTO face_ignored(vec) VALUES (?)", (row[0],))
            self.con.execute("DELETE FROM face_clusters WHERE id=?", (cluster_id,))
            audit(self.con, self.s, "faces.ignored", str(cluster_id), f"{row[1]} visage(s)")

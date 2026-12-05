"""Catalogue des permissions et rôles livrés par défaut."""
from __future__ import annotations

# (code, domaine, libellé affiché dans la matrice d'administration)
PERMISSIONS: list[tuple[str, str, str]] = [
    ("library.view", "Bibliothèque", "Voir la bibliothèque"),
    ("library.import", "Bibliothèque", "Importer des vidéos"),
    ("library.delete", "Bibliothèque", "Retirer des vidéos de la bibliothèque"),
    ("library.relink", "Bibliothèque", "Relier un disque ou un dossier déplacé"),
    ("meta.edit", "Métadonnées", "Modifier les métadonnées et tags"),
    ("transcript.edit", "Métadonnées", "Corriger les transcriptions"),
    ("search.use", "Recherche", "Utiliser la recherche"),
    ("media.play", "Recherche", "Lire les vidéos"),
    ("media.view_sensitive", "Recherche", "Voir les vidéos marquées sensibles"),
    ("faces.search", "Personnalités", "Rechercher une personnalité dans les vidéos (visage, voix)"),
    ("faces.manage", "Personnalités", "Gérer les personnalités, leurs photos et voix, nommer les visages fréquents"),
    ("export.clip", "Export", "Exporter des extraits"),
    ("export.report", "Export", "Exporter des rapports et sous-titres"),
    ("export.original", "Export", "Copier le fichier original"),
    ("jobs.view", "Indexation", "Voir la file d'indexation"),
    ("jobs.manage", "Indexation", "Piloter l'indexation (pause, priorité, relance)"),
    ("settings.hardware", "Indexation", "Modifier les réglages matériels"),
    ("users.manage", "Administration", "Gérer les utilisateurs"),
    ("roles.manage", "Administration", "Gérer les rôles et permissions"),
    ("collections.manage_acl", "Administration", "Gérer les collections et leurs accès"),
    ("audit.view", "Administration", "Consulter le journal d'audit"),
]

ALL_PERMISSIONS: frozenset[str] = frozenset(code for code, _, _ in PERMISSIONS)

ADMIN_ROLE = "Administrateur"

# nom -> (description, permissions, accès par défaut aux collections non restreintes)
DEFAULT_ACCESS = {
    ADMIN_ROLE: "write", "Archiviste": "write", "Documentaliste": "read", "Consultant": "read", "Invité": "none",
}

DEFAULT_ROLES: dict[str, tuple[str, set[str]]] = {
    ADMIN_ROLE: ("Tous les droits ; rôle non supprimable", set(ALL_PERMISSIONS)),
    "Archiviste": (
        "Importe, indexe, documente et exporte",
        {
            "library.view", "library.import", "library.relink", "meta.edit", "transcript.edit",
            "search.use", "media.play", "media.view_sensitive", "export.clip", "export.report",
            "export.original", "jobs.view", "jobs.manage", "faces.search", "faces.manage",
        },
    ),
    "Documentaliste": (
        "Cherche, lit, exporte des extraits et rapports",
        {"library.view", "search.use", "media.play", "export.clip", "export.report", "jobs.view", "faces.search"},
    ),
    "Consultant": (
        "Cherche et lit, sans export",
        {"library.view", "search.use", "media.play"},
    ),
    "Invité": (
        "Lecture limitée aux collections explicitement autorisées",
        {"search.use", "media.play"},
    ),
}

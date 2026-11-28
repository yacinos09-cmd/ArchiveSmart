# ArchiVision 0.1 — MVP (phase 1)

[![Build Windows](https://github.com/yacinos09-cmd/ArchiveSmart/actions/workflows/build-windows.yml/badge.svg)](https://github.com/yacinos09-cmd/ArchiveSmart/actions/workflows/build-windows.yml)

Logiciel Windows de gestion, d'indexation et de recherche dans des archives vidéo, 100 % local.

## Télécharger l'exécutable

GitHub compile automatiquement l'application à chaque modification :

- **Dernière compilation** : onglet **Actions** → dernier run « Build Windows » réussi → section **Artifacts** :
  `ArchiVision-x.y.z-installeur` (installeur `.exe`) ou `ArchiVision-x.y.z-portable` (dossier zippé, sans installation).
- **Version publiée** : créez un tag (`git tag v0.1.0 && git push --tags`, ou bouton *Releases → Draft a new release*
  avec un tag `v0.1.0`) : l'installeur est alors attaché à la Release.

## Ce que fait cette version

- **Comptes et droits** : premier administrateur créé au lancement (avec code de récupération), connexion Argon2id,
  verrouillage après 5 échecs, 5 rôles livrés (Administrateur, Archiviste, Documentaliste, Consultant, Invité),
  matrice de 19 permissions modifiable, collections restreintes avec accès par rôle ou par utilisateur,
  vidéos « sensibles », journal d'audit.
- **Bibliothèque** : import de dossiers, de disques ou de fichiers (MP4, MOV, MKV, AVI, MXF, MTS…), détection des
  doublons par empreinte, disques externes reconnus même sous une autre lettre, métadonnées (titre, date, lieu,
  projet, collection, tags, notes).
- **Indexation en arrière-plan** dans un processus séparé : analyse FFmpeg, vignettes, transcription horodatée
  (faster-whisper, mots à la milliseconde), file persistante avec reprise après coupure, pause/reprise,
  priorité, priorité processus basse, pause sur batterie, repli CPU si le GPU échoue.
- **Recherche** plein texte dans la parole (accents ignorés, phrases exactes, exclusions) et dans les
  métadonnées, filtres `projet:` `lieu:` `langue:` `date:2015..2018` `collection:` `tag:`, résultats regroupés
  par moment avec extrait surligné ; seules les vidéos autorisées apparaissent.
- **Lecteur** : saut direct au timecode, marqueurs des résultats sur la timeline, transcription synchronisée et
  corrigeable, image par image, raccourcis J/K/L, points In/Out.
- **Exports** : extrait rapide (copie de flux) ou précis (ré-encodé), sous-titres SRT/VTT, rapport CSV,
  copie de l'original.

La recherche visuelle (SigLIP 2, YOLO) est la phase 2 : le schéma et l'architecture sont prêts à l'accueillir.

## Installation pour le développement (Windows 10/11 x64)

1. Installer **Python 3.12 x64** (python.org, cocher « Add to PATH »).
2. Télécharger un build **FFmpeg LGPL** (gyan.dev « essentials » ou BtbN « lgpl ») et copier `ffmpeg.exe` et
   `ffprobe.exe` dans `vendor\ffmpeg\`.
3. Lancer `scripts\setup_dev.bat` (crée `.venv`, installe les dépendances ; ajoute CUDA/cuDNN si `nvidia-smi`
   répond).
4. Lancer `scripts\run.bat`.

Au premier import, le modèle Whisper (≈ 0,5 à 1,6 Go selon le profil) est téléchargé une fois dans
`C:\ProgramData\ArchiVision\models`. **Poste sans Internet** : copiez le dossier du modèle CTranslate2 sous le nom
`models\faster-whisper-<modèle>` (ex. `faster-whisper-large-v3-turbo`, `faster-whisper-small`).

Pour essayer l'interface sans aucun modèle : `set ARCHIVISION_FAKE_ASR=1` avant `python -m archivision`
(transcription de démonstration).

## Créer l'installeur en local

```
scripts\build.bat
```

Le script lance les tests, produit `dist\ArchiVision\ArchiVision.exe` avec PyInstaller puis, si
[Inno Setup 6](https://jrsoftware.org/isinfo.php) est installé, `dist\installer\ArchiVision-0.1.0-setup.exe`.
L'installeur crée `C:\ProgramData\ArchiVision` accessible en écriture à tous les comptes Windows : la base est
partagée par la machine et les droits sont gérés par les comptes ArchiVision.

GPU dans la version installée : copiez les DLL CUDA 12 / cuDNN 9 (`cublas64_12.dll`, `cublasLt64_12.dll`,
`cudnn*.dll`) dans un dossier `cuda\` à côté de `ArchiVision.exe`, ou installez le CUDA Toolkit 12. Sans elles,
l'indexation passe automatiquement sur le processeur.

`ArchiVision.exe --selftest` vérifie l'exécutable sans interface (résultat dans `selftest.log`).

## Tests

```
pip install -e .[dev]
python -m pytest -q
```

## Données

| Emplacement | Contenu |
| --- | --- |
| `C:\ProgramData\ArchiVision\library.db` | Base SQLite (WAL) : vidéos, transcriptions, comptes, audit |
| `…\cache\thumbs\` | Vignettes |
| `…\models\` | Modèles IA |
| `…\settings.json` | Réglages d'indexation |
| `…\logs\` | `app.log`, `indexer.log` |

Sauvegarde : fermer l'application puis copier le dossier `C:\ProgramData\ArchiVision`.
Variable `ARCHIVISION_HOME` : déplace ce dossier (disque dédié, tests).

## Structure

```
src/archivision/
  app.py               point d'entrée (+ --selftest)
  config.py            chemins, réglages
  domain/permissions   catalogue des permissions, rôles par défaut
  infra/               SQLite + migrations, FFmpeg
  services/            auth, autorisations, administration, bibliothèque, recherche, export
  indexing/            file de tâches, étapes, processus indexeur
  ai/                  matériel, transcription
  ui/                  écrans PySide6
tests/                 sécurité, pipeline + recherche, interface (hors écran)
packaging/             PyInstaller, Inno Setup
.github/workflows/     compilation Windows automatique
```

## Limites connues de la 0.1

- La transcription réelle (faster-whisper) et la lecture vidéo sont à valider sur un poste Windows réel
  (la CI teste avec le moteur de démonstration).
- Un administrateur Windows peut copier `library.db` : chiffrement SQLCipher prévu en phase 3.
- Une seule piste audio transcrite (la première) ; choix de piste pour les MXF multipistes en phase 2.
- L'exécutable n'est pas signé : Windows SmartScreen affichera un avertissement (« Informations complémentaires »
  → « Exécuter quand même ») tant qu'aucun certificat de signature de code n'est utilisé.

# ArchiVision 0.2 — phase 2 : recherche dans les images et personnalités

[![Build Windows](https://github.com/yacinos09-cmd/ArchiveSmart/actions/workflows/build-windows.yml/badge.svg)](https://github.com/yacinos09-cmd/ArchiveSmart/actions/workflows/build-windows.yml)

Logiciel de gestion, d'indexation et de recherche dans des archives vidéo, 100 % local,
pour **Windows 10/11** et **macOS 13 ou plus récent** (Apple Silicon et Intel), avec les mêmes fonctionnalités.

[![Build macOS](https://github.com/yacinos09-cmd/ArchiveSmart/actions/workflows/build-macos.yml/badge.svg)](https://github.com/yacinos09-cmd/ArchiveSmart/actions/workflows/build-macos.yml)

## Télécharger l'exécutable

GitHub compile automatiquement l'application à chaque modification :

- **Dernière compilation** : onglet **Actions** → dernier run « Build Windows » réussi → section **Artifacts** :
  `ArchiVision-x.y.z-installeur` (installeur `.exe`) ou `ArchiVision-x.y.z-portable` (dossier zippé, sans installation).
- **Version publiée** : créez un tag (`git tag v0.1.0 && git push --tags`, ou bouton *Releases → Draft a new release*
  avec un tag `v0.1.0`) : l'installeur est alors attaché à la Release.

### macOS

- **Télécharger** : onglet **Actions** → dernier run « Build macOS » réussi → **Artifacts** :
  `ArchiVision-x.y.z-macOS-AppleSilicon` (Mac M1, M2, M3, M4…) ou `ArchiVision-x.y.z-macOS-Intel`.
  (Menu Pomme → *À propos de ce Mac* : « Puce Apple » = Apple Silicon, « Processeur Intel » = Intel.)
- **Installer** : ouvrir le `.dmg`, glisser *ArchiVision* dans *Applications*.
- **Premier lancement** : l'application n'est pas encore signée par un certificat Apple Developer, macOS la
  bloque donc la première fois. Double-cliquez une fois sur ArchiVision (message « non ouvert »), puis
  *Réglages Système → Confidentialité et sécurité* → en bas, *Ouvrir quand même* → confirmez avec votre mot de
  passe. Les lancements suivants sont normaux. (Alternative dans Terminal :
  `xattr -dr com.apple.quarantine /Applications/ArchiVision.app`.)
- **Données** : `/Users/Shared/ArchiVision` (partagé par tous les comptes du Mac), même contenu que
  `C:\ProgramData\ArchiVision` sous Windows. Disques externes reconnus par leur identifiant (UUID), même renommés.
- **Différences** : pas de CUDA sur Mac, la transcription et l'analyse des images tournent sur le processeur ;
  l'export précis utilise l'encodeur matériel VideoToolbox.
  Raccourci de recherche : ⌘K.
- **Développement** : `scripts/setup_dev.sh` puis `scripts/run.sh` ; `scripts/build_macos.sh` produit le `.dmg`.
  FFmpeg est compilé depuis les sources officielles en LGPL par `scripts/build_ffmpeg_macos.sh`.

## Ce que fait cette version

- **Comptes et droits** : premier administrateur créé au lancement (avec code de récupération), connexion Argon2id,
  verrouillage après 5 échecs, 5 rôles livrés (Administrateur, Archiviste, Documentaliste, Consultant, Invité),
  matrice de 21 permissions modifiable, collections restreintes avec accès par rôle ou par utilisateur,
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

### Nouveautés de la phase 2 (0.2)

- **Analyse des images, en option** : deux cases à cocher à l'import (décochées par défaut, cochables par défaut
  dans *Réglages*), ou après coup par clic droit dans la Bibliothèque → *Analyser les images (scènes, visages)…*.
  Une image est analysée toutes les 2 s (réglable), en une seule passe FFmpeg partagée par les deux analyses.
- **Recherche de ce qu'on voit** avec SigLIP 2 (Apache 2.0, ONNX quantifié, ~400 Mo téléchargés au premier usage,
  multilingue) : `voir: foule devant un hôpital`, `voir: drapeau`, `voir: port avec des bateaux`.
  Sans préfixe, la parole et les images sont cherchées ensemble et fusionnées ; `dit:` limite à la parole.
  Les plans fixes sont dédupliqués et la vignette affichée est l'image exacte retrouvée.
- **Personnalités** (onglet dédié) : créez une fiche (ex. « Ministre de la Santé »), ajoutez 2 à 5 photos de
  référence, puis *Rechercher dans les vidéos* : toutes ses apparitions, avec le visage trouvé, le timecode et le
  taux de ressemblance ; double-clic pour ouvrir le lecteur au bon moment avec les marqueurs.
  Aussi dans la barre de recherche : `personne:"Ministre de la Santé"`, ou `personne:"Ministre" budget` pour les
  moments où il apparaît à moins de 30 s d'un passage où « budget » est dit.
  Détection YuNet + reconnaissance SFace (OpenCV Zoo, MIT / Apache 2.0) livrées avec l'application : fonctionne
  hors ligne. La reconnaissance faciale peut se tromper : vérifiez les résultats, et ajustez le seuil (0,40 par
  défaut) si besoin.
- **Droits** : deux nouvelles permissions, *Rechercher une personnalité* (Archiviste, Documentaliste) et
  *Gérer les personnalités et leurs photos* (Archiviste) ; les collections restreintes s'appliquent aussi aux
  résultats visuels ; recherches et ajouts de photos tracés dans le journal d'audit.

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
| `C:\ProgramData\ArchiVision\library.db` (Mac : `/Users/Shared/ArchiVision/library.db`) | Base SQLite (WAL) : vidéos, transcriptions, comptes, audit |
| `…\cache\thumbs\` | Vignettes |
| `…\models\` | Modèles IA (Whisper, SigLIP 2) |
| `…\persons\` | Photos de référence des personnalités |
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
  ai/                  matériel, transcription, vision (SigLIP 2, visages)
  ui/                  écrans PySide6
tests/                 sécurité, pipeline + recherche, interface (hors écran)
packaging/             PyInstaller, Inno Setup
.github/workflows/     compilation Windows automatique
```

## Limites connues

- La transcription réelle (faster-whisper) et la lecture vidéo sont à valider sur un poste Windows réel
  (la CI teste avec le moteur de démonstration).
- Un administrateur Windows peut copier `library.db` : chiffrement SQLCipher prévu en phase 3.
- Une seule piste audio transcrite (la première).
- L'analyse des images tourne sur le processeur (ONNX Runtime) ; sa durée dépend de la machine et de
  l'intervalle choisi. Le seuil de recherche visuelle est réglable dans *Réglages*.
- L'exécutable n'est pas signé : Windows SmartScreen affichera un avertissement (« Informations complémentaires »
  → « Exécuter quand même ») tant qu'aucun certificat de signature de code n'est utilisé.

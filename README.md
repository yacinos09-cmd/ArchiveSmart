# ArchiVision 0.3 — phase 3 : texte à l'écran, intervenants et voix, visages fréquents

[![Build Windows](https://github.com/yacinos09-cmd/ArchiveSmart/actions/workflows/build-windows.yml/badge.svg)](https://github.com/yacinos09-cmd/ArchiveSmart/actions/workflows/build-windows.yml)

Logiciel de gestion, d'indexation et de recherche dans des archives vidéo, 100 % local,
pour **Windows 10/11** et **macOS 13 ou plus récent** (Mac Apple Silicon : M1 et suivants), avec les mêmes fonctionnalités.

[![Build macOS](https://github.com/yacinos09-cmd/ArchiveSmart/actions/workflows/build-macos.yml/badge.svg)](https://github.com/yacinos09-cmd/ArchiveSmart/actions/workflows/build-macos.yml)

## Télécharger l'exécutable

GitHub compile automatiquement l'application à chaque modification :

- **Dernière compilation** : onglet **Actions** → dernier run « Build Windows » réussi → section **Artifacts** :
  `ArchiVision-x.y.z-installeur` (installeur `.exe`) ou `ArchiVision-x.y.z-portable` (dossier zippé, sans installation).
- **Version publiée** : créez un tag (`git tag v0.1.0 && git push --tags`, ou bouton *Releases → Draft a new release*
  avec un tag `v0.1.0`) : l'installeur est alors attaché à la Release.

### macOS

- **Télécharger** : onglet **Actions** → dernier run « Build macOS » réussi → **Artifacts** :
  `ArchiVision-x.y.z-macOS-AppleSilicon` (Mac M1, M2, M3, M4… ; menu Pomme → *À propos de ce Mac* doit
  indiquer « Puce Apple » — les anciens Mac Intel ne sont pas pris en charge).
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

### Nouveautés de la phase 3 (0.3)

Trois nouvelles analyses, toujours **optionnelles** (cases à cocher à l'import, ou clic droit dans la
Bibliothèque → *Analyses optionnelles…* pour les vidéos déjà importées), et 100 % hors ligne :

- **Texte à l'écran** : les bandeaux (« Ahmed Hassan, ministre de la Santé »), titres, panneaux et cartons sont
  lus (modèles PP-OCRv3, Apache 2.0) et deviennent cherchables, avec leur durée d'affichage. Sans préfixe, ils sont
  cherchés avec la parole et les images ; `texte: ministre` limite au texte affiché. Accents et mots collés par la
  lecture n'empêchent pas de retrouver un bandeau (« sante » trouve « Santé », « ministre » trouve
  « MinistredelaSante »).
- **Intervenants et voix** : chaque passage transcrit reçoit une signature vocale (CAM++, Apache 2.0), et les
  passages sont regroupés par voix : le lecteur affiche *[Intervenant 1]*, *[Intervenant 2]*… ou le **nom** de la
  personnalité si sa voix est connue. Pour apprendre une voix : dans la fiche de la personnalité, *Ajouter un
  enregistrement de sa voix…* (10 s à 1 min où elle parle seule, audio ou vidéo), ou dans le lecteur, clic droit
  sur un passage → *Cette voix est celle de…*. La recherche `personne:"Nom"` et l'onglet Personnalités trouvent
  alors ses prises de parole **même quand elle n'est pas à l'image**.
- **Visages fréquents** (onglet Personnalités) : regroupe les visages nets qui reviennent dans les vidéos et ne
  correspondent à aucune fiche (« vu dans 47 vidéos »). *Nommer…* crée la fiche avec les meilleurs visages comme
  photos de référence (ou complète une fiche existante) ; *Ignorer* écarte un figurant.
- **Collections** (Administration → Collections et accès) : *Renommer…* et *Supprimer…*. Les vidéos d'une
  collection supprimée ne sont jamais effacées : l'administrateur choisit la collection où les ranger (avertissement
  si une collection restreinte risque de devenir visible). Tout est tracé dans le journal d'audit.

### 0.3.1

- **Menus avant la recherche** : à gauche de la barre de recherche, *Toutes les années* / une année de tournage, et
  *Toutes les collections* / une collection. Seules les années et collections des vidéos que l'utilisateur a le
  droit de voir sont proposées ; changer un menu relance la recherche affichée.
- **Ouvrir le dossier du fichier** (Mac : *Afficher dans le Finder*) : bouton au-dessus des résultats et clic droit
  sur un résultat ; ouvre le dossier de la vidéo sur le disque avec le fichier sélectionné. Réservé aux rôles qui
  ont le droit *Copier le fichier original* (Administrateur, Archiviste par défaut) et tracé dans le journal d'audit.

### 0.3.2

- **Disque réseau (adresse IP)** : à l'import, *Disque réseau (adresse IP)…* puis l'adresse du dossier partagé
  (`\\192.168.1.20\Archives`, `smb://192.168.1.20/Archives/JT` ou un nom de serveur), l'utilisateur
  (`DOMAINE\utilisateur` si besoin) et le mot de passe. Windows peut mémoriser le mot de passe (Gestionnaire
  d'identification) pour se reconnecter seul ; macOS monte le partage dans /Volumes. Le mot de passe n'est jamais
  enregistré dans la base ArchiVision. Les vidéos sont retrouvées après une reconnexion, même si le partage est
  remonté sous un autre nom.
- **Dossiers suivis** : un dossier importé avec la case *Suivre ce dossier* (cochée par défaut) est revérifié à
  chaque ouverture ; les nouvelles vidéos sont proposées (*Importer et indexer*, *Ignorer*, *Plus tard*) avec la
  collection, le projet, le lieu et les analyses du premier import. Bibliothèque → *Dossiers suivis…* : liste,
  *Vérifier maintenant*, *Ne plus suivre*. Les vidéos retirées, ignorées ou déjà présentes ailleurs ne sont pas
  reproposées ; un dossier injoignable (disque débranché, réseau) est signalé sans bloquer.
- **Visages fréquents** : un clic sur un visage affiche la liste des vidéos où il apparaît (vignette, date,
  nombre d'images, premier et dernier timecode) ; double-clic pour ouvrir la vidéo à sa première apparition.
- **Lecteur** : la vidéo se met en pause quand on quitte l'onglet Lecteur.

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
| `…\persons\` | Photos de référence des personnalités (les voix sont des signatures dans la base) |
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
- Texte à l'écran : alphabet latin (avec é, è, à), chiffres et sinogrammes ; l'écriture arabe n'est pas encore lue.
  Lecture toutes les 4 s (réglable), en 960 px de large.
- Voix : la signature est calculée par passage de transcription ; un passage où deux personnes parlent est
  attribué à la voix dominante. Seuil de ressemblance des voix réglable (0,45 par défaut).
- L'exécutable n'est pas signé : Windows SmartScreen affichera un avertissement (« Informations complémentaires »
  → « Exécuter quand même ») tant qu'aucun certificat de signature de code n'est utilisé.

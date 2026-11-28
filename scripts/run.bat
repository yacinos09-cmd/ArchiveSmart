@echo off
cd /d "%~dp0\.."
call .venv\Scripts\activate.bat
REM Décommentez pour tester l'interface sans télécharger de modèle Whisper :
REM set ARCHIVISION_FAKE_ASR=1
python -m archivision

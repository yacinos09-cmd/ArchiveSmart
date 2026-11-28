@echo off
REM Construit dist\ArchiVision\ArchiVision.exe puis, si Inno Setup est installé, l'installeur.
cd /d "%~dp0\.."
call .venv\Scripts\activate.bat
python -m pytest -q || (echo Tests en echec : build annule & exit /b 1)
pyinstaller packaging\archivision.spec --noconfirm --clean || exit /b 1
set ISCC="C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if exist %ISCC% (
  %ISCC% packaging\installer.iss
  echo Installeur : dist\installer\
) else (
  echo Inno Setup 6 non trouve : seul dist\ArchiVision\ a ete genere.
)

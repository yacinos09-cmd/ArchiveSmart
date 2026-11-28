@echo off
REM Prépare l'environnement de développement Windows (Python 3.11 ou 3.12 x64 requis)
cd /d "%~dp0\.."
py -3.12 -m venv .venv || py -3 -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -e .[dev]
REM GPU NVIDIA (optionnel) : bibliothèques CUDA 12 / cuDNN 9 utilisées par faster-whisper
nvidia-smi >nul 2>&1 && pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*" nvidia-ml-py
if not exist vendor\ffmpeg\ffmpeg.exe (
  echo.
  echo [!] Copiez ffmpeg.exe et ffprobe.exe ^(build LGPL, ex. gyan.dev ou BtbN^) dans vendor\ffmpeg\
)
echo.
echo Environnement pret. Lancer : scripts\run.bat

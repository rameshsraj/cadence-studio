@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    python -m venv .venv || goto failed
)
.venv\Scripts\python.exe -c "import customtkinter, imageio_ffmpeg, yt_dlp, fast_langdetect, ctranslate2, sentencepiece, huggingface_hub, text_unidecode" 2>nul || (
    .venv\Scripts\python.exe -m pip install -r requirements.txt || goto failed
)
.venv\Scripts\python.exe titles.py || echo Translation unavailable. Using Latin lettering instead.
start "" .venv\Scripts\pythonw.exe app.py
exit /b
:failed
echo Setup failed. Check Python 3.11+ and your internet connection.
pause
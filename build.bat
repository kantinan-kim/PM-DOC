@echo off
rem Rebuild PM-Report-Updater.exe  (close the running program first)
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  .venv\Scripts\python -m pip install python-docx lxml Pillow rapidocr-onnxruntime pywebview pyinstaller
)
rem keep the program's own history.json and logo (the build clears the app folder)
if exist app\PM-Report-Updater\history.json copy /y app\PM-Report-Updater\history.json build\history.keep >nul
for %%f in (logo.png logo.jpg logo.jpeg) do if exist app\PM-Report-Updater\%%f copy /y app\PM-Report-Updater\%%f build\%%f.keep >nul
.venv\Scripts\pyinstaller --noconfirm --clean --windowed --name PM-Report-Updater ^
  --paths src --collect-all rapidocr_onnxruntime --hidden-import ocr --hidden-import profiles ^
  --add-data "%~dp0src\ui;ui" ^
  --distpath "%~dp0app" --workpath "%~dp0build" --specpath "%~dp0build" src\webapp.py
if errorlevel 1 (
  echo BUILD FAILED - is the program still open?
  exit /b 1
)
if exist build\history.keep (copy /y build\history.keep app\PM-Report-Updater\history.json >nul) else (copy /y history.json app\PM-Report-Updater\ >nul 2>&1)
for %%f in (logo.png logo.jpg logo.jpeg) do if exist build\%%f.keep copy /y build\%%f.keep app\PM-Report-Updater\%%f >nul
echo.
echo Done: app\PM-Report-Updater\PM-Report-Updater.exe

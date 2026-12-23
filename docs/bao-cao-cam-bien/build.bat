@echo off
setlocal
cd /d "%~dp0"
set "NO_OPEN="
set "NO_PAUSE="
if /i "%~1"=="--no-open" set "NO_OPEN=1"
if /i "%~2"=="--no-pause" set "NO_PAUSE=1"
set "OUTDIR=%CD%"
if defined AWCAR_LATEX_OUTDIR set "OUTDIR=%AWCAR_LATEX_OUTDIR%"
if not exist "%OUTDIR%\" mkdir "%OUTDIR%" 2>nul
if not exist "%OUTDIR%\" (
  echo Cannot create output folder: "%OUTDIR%"
  goto fail
)
if not exist "main.tex" (
  echo Cannot find main.tex in "%CD%".
  goto fail
)
where tectonic.exe >nul 2>&1
if not errorlevel 1 (
  set "TECTONIC=tectonic.exe"
  goto tectonic
)
set "TECTONIC=%~dp0..\..\build\tools\tectonic\tectonic.exe"
if exist "%TECTONIC%" goto tectonic
where xelatex.exe >nul 2>&1
if not errorlevel 1 goto xelatex
echo No LaTeX compiler found. Install Tectonic or XeLaTeX and retry.
echo On this computer, check build\tools\tectonic\tectonic.exe in AW-Car.
goto fail
:tectonic
echo Building with Tectonic...
"%TECTONIC%" --outdir "%OUTDIR%" main.tex
if errorlevel 1 goto fail
goto done
:xelatex
echo Building with XeLaTeX...
xelatex -interaction=nonstopmode -halt-on-error -output-directory="%OUTDIR%" main.tex
if errorlevel 1 goto fail
xelatex -interaction=nonstopmode -halt-on-error -output-directory="%OUTDIR%" main.tex
if errorlevel 1 goto fail
:done
if not exist "%OUTDIR%\main.pdf" (
  echo Build ended without creating main.pdf.
  goto fail
)
echo Build successful: "%OUTDIR%\main.pdf"
if not defined NO_OPEN start "" "%OUTDIR%\main.pdf"
exit /b 0
:fail
echo Build failed. If main.pdf is open, close it and try again.
if not defined NO_PAUSE pause
exit /b 1

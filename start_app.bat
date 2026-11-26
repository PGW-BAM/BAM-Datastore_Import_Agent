@echo off
rem BAM Data Store, Variante 3 (App): Start per Doppelklick, ohne Konsole.
rem
rem Diese Datei startet sich zuerst verkleinert neu (die Konsole ist nur ein kurzes Aufblitzen), sucht ein Python und
rem startet damit app\launcher.pyw (pythonw, ohne Konsole). Alles Weitere, Einrichten und Starten, macht dieses
rem kleine Fenster. Das Menü mit Konsole gibt es weiter als start_konsole.bat.
rem
rem Pfade mit Leerzeichen, Klammern, & und %: Die Werte stehen in Anführungszeichen und werden mit verzögerter
rem Expansion (!NAME!) gelesen; %~f0 und %%~dpI werden nicht noch einmal ausgewertet.
setlocal EnableExtensions DisableDelayedExpansion
if /i "%~1"=="/go" goto :go
if /i "%~1"=="/msg" goto :msg
rem Not start "" /min "%~f0": start would hand the quoted path to cmd /c, which then drops the quotes and a & in
rem the path breaks the line. With "call" in front the quotes stay. (A ^ in a folder name is not supported.)
start "" /min cmd /d /c call "%~f0" /go
exit /b 0

:go
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"
setlocal EnableDelayedExpansion
set "PYEXE="
for /f "usebackq delims=" %%P in (`py -3 -c "import sys;print(sys.executable)" ^<nul 2^>nul`) do set "PYEXE=%%P"
if defined PYEXE if exist "!PYEXE!" goto :have_python
set "PYEXE="
for /f "usebackq delims=" %%P in (`python -c "import sys;print(sys.executable)" ^<nul 2^>nul`) do set "PYEXE=%%P"
if not defined PYEXE goto :no_python
if not exist "!PYEXE!" goto :no_python
:have_python
set "PYW="
for %%I in ("!PYEXE!") do set "PYW=%%~dpI"
set "PYW=!PYW!pythonw.exe"
if not exist "!PYW!" goto :no_python
start "" "!PYW!" "!ROOT!\app\launcher.pyw"
exit /b 0

:no_python
chcp 65001 <nul >nul
powershell -NoProfile -Command "Add-Type -AssemblyName System.Windows.Forms; [void][System.Windows.Forms.MessageBox]::Show('Auf diesem Rechner wurde kein Python gefunden. Die App braucht Python ab Version 3.11. Sie bekommen es im Softwareportal oder auf python.org. Danach BAM Data Store bitte erneut starten.', 'BAM Data Store')" <nul >nul 2>nul
if not errorlevel 1 exit /b 0
rem No PowerShell: a normal window with the same message (this one is minimised).
start "BAM Data Store" cmd /d /c call "%~f0" /msg
exit /b 0

:msg
chcp 65001 <nul >nul
echo Auf diesem Rechner wurde kein Python gefunden.
echo Die App braucht Python ab Version 3.11. Sie bekommen es im Softwareportal oder auf python.org.
echo Danach BAM Data Store bitte erneut starten.
echo(
pause
exit /b 0

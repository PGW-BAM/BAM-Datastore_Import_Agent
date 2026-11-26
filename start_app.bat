@echo off
rem BAM Data Store, Variante 3 (App): Start per Doppelklick, ohne Konsole.
rem
rem Diese Datei startet sich zuerst verkleinert neu (die Konsole ist nur ein kurzes Aufblitzen), sucht ein Python und
rem startet damit app\launcher.pyw (pythonw, ohne Konsole). Alles Weitere, Einrichten und Starten, macht dieses
rem kleine Fenster. Das Menü mit Konsole gibt es weiter als start_konsole.bat.
rem
rem Pfade mit Leerzeichen, Klammern, & und %: Die Werte stehen in Anführungszeichen und werden mit verzögerter
rem Expansion (!NAME!) gelesen; %~f0 und %%~dpI werden nicht noch einmal ausgewertet.
rem
rem Grenzen: Ein Ordnername mit ^ oder mit %NAME% einer gesetzten Variablen verfälscht den Neustart. Das merkt die
rem erste Instanz daran, dass die zweite ihre Marke (%TEMP%\bam_app_start_*.tmp) nicht löscht, und zeigt dann eine
rem Meldung. Ein Pfad mit ! kann nicht eingerichtet werden. Die Pfade von Python werden nie als Text durchgereicht,
rem wenn der Startkonsole pyw.exe vorliegt (sonst chcp 65001 und PYTHONIOENCODING=utf-8 vor der Suche).
rem
rem Für Tests: BAM_APP_BAT_TEST=1 startet ohne Fenster (/b) und gibt Meldungen als Text aus statt als Fenster.
setlocal EnableExtensions DisableDelayedExpansion
if /i "%~1"=="/go" goto :go
if /i "%~1"=="/msg" goto :msg
set "TOK=%TEMP%\bam_app_start_%RANDOM%%RANDOM%.tmp"
>"%TOK%" echo x
set "SMODE=/min"
if defined BAM_APP_BAT_TEST set "SMODE=/b"
start "" %SMODE% cmd /d /c call "%~f0" /go "%TOK%"
set "N=0"
:wait_token
if not exist "%TOK%" exit /b 0
set /a N+=1
if %N% GEQ 8 goto :lost
ping -n 2 127.0.0.1 >nul
goto :wait_token

:lost
del "%TOK%" >nul 2>nul
chcp 65001 <nul >nul
set "BAM_FB_DIRECT=1"
set "BAM_APP_MSG=Die App ließ sich nicht starten. Der Name des Ordners, in dem sie liegt, enthält wohl ein Sonderzeichen (Prozentzeichen oder Zirkumflex). Bitte den Ordner umbenennen oder an einen anderen Ort verschieben."
goto :box

:go
set "TOK=%~2"
if defined TOK del "%TOK%" >nul 2>nul
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"
setlocal EnableDelayedExpansion
chcp 65001 <nul >nul
set "PYTHONIOENCODING=utf-8"
rem With the py launcher no path has to pass through text (code pages of cmd and of Python differ).
where pyw >nul 2>nul
if errorlevel 1 goto :lookup
py -3 -c "import sys" <nul >nul 2>nul
if errorlevel 1 goto :lookup
start "" pyw -3 "!ROOT!\app\launcher.pyw"
exit /b 0

:lookup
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
if not exist "!PYW!" goto :python_console
start "" "!PYW!" "!ROOT!\app\launcher.pyw"
exit /b 0

:python_console
rem No pythonw.exe next to python.exe: the same start with python.exe, the console window minimised.
start "" %SMODE% "!PYEXE!" "!ROOT!\app\launcher.pyw"
exit /b 0

:no_python
set "BAM_APP_MSG=Auf diesem Rechner wurde kein Python gefunden. Die App braucht Python ab Version 3.11. Sie bekommen es im Softwareportal oder auf python.org. Danach BAM Data Store bitte erneut starten."
goto :box

:box
rem BAM_APP_MSG is the text. A message box through PowerShell (a command, not a script file: the execution policy does
rem not matter); without PowerShell a normal console window with the same text.
if defined BAM_APP_BAT_TEST echo BOX: %BAM_APP_MSG%
if defined BAM_APP_BAT_TEST exit /b 0
chcp 65001 <nul >nul
powershell -NoProfile -Command "Add-Type -AssemblyName System.Windows.Forms; [void][System.Windows.Forms.MessageBox]::Show($env:BAM_APP_MSG, 'BAM Data Store')" <nul >nul 2>nul
if not errorlevel 1 exit /b 0
if defined BAM_FB_DIRECT goto :msg
start "BAM Data Store" cmd /d /c call "%~f0" /msg
exit /b 0

:msg
chcp 65001 <nul >nul
echo %BAM_APP_MSG%
echo(
pause
exit /b 0

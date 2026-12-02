@echo off
rem BAM Data Store, Variante 3 (App): Start mit Konsole und Menü.
rem
rem Der gewöhnliche Start ist start_app.bat (ohne Konsole, mit Browseroberfläche). Diese Datei bleibt für alle, die
rem die Befehle von "python -m bam_app" lieber im Menü wählen. Sie richtet die App einmalig ein (.venv neben dieser
rem Datei, dieselbe wie bei start_app.bat) und zeigt ein Menü.
rem
rem Arbeitsordner (projects\, profiles\): ein eigener Ordner, nicht das Repository der App. Zum Ändern die
rem Umgebungsvariable BAM_APP_WORKSPACE setzen; ohne sie gilt der Ordner aus den Einstellungen der App (Schlüssel
rem workspace in ~/.bam_app/config.toml), sonst die folgende Zeile.
setlocal EnableExtensions DisableDelayedExpansion
set "WS=%USERPROFILE%\BAM_DataStore_Arbeitsordner"
if defined BAM_APP_WORKSPACE set "WS=%BAM_APP_WORKSPACE%"
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"
set "VENV=%ROOT%\.venv"
set "PY=%VENV%\Scripts\python.exe"
set "MARK=%VENV%\bam_app.ok"
set "EXTRAS=standard,openbis,anthropic,openai,keys,web"
setlocal EnableDelayedExpansion

set "OLDCP="
for /f "tokens=2 delims=:." %%A in ('chcp ^<nul') do set /a "OLDCP=%%A" 2>nul
chcp 65001 <nul >nul
title BAM Data Store - Variante 3 (Konsole)

call :clean WS
if not exist "!ROOT!\app\pyproject.toml" goto :wrong_place

rem ---------------------------------------------------------------- Einrichtung
if exist "!PY!" goto :have_venv
call :find_python
if not defined BASEPY goto :no_python
echo Die App wird eingerichtet. Das geschieht einmalig und dauert einige Minuten.
echo(
!BASEPY! -m venv "!VENV!" <nul
if errorlevel 1 goto :venv_failed
if not exist "!PY!" goto :venv_failed
:have_venv
rem A changed pyproject.toml (other hash in the marker) installs again, as in the launcher.
call :get_hash
set "LEVEL="
if exist "!MARK!" set /p LEVEL=<"!MARK!"
if exist "!MARK!" if defined HASH if not "!LEVEL!"=="!HASH!" del "!MARK!" >nul 2>nul
if not exist "!MARK!" call :install
if not exist "!MARK!" goto :install_failed
"!PY!" -c "import bam_app" <nul >nul 2>nul
if not errorlevel 1 goto :installed
del "!MARK!" >nul 2>nul
call :install
if not exist "!MARK!" goto :install_failed
"!PY!" -c "import bam_app" <nul >nul 2>nul
if errorlevel 1 goto :install_failed
:installed
rem Without BAM_APP_WORKSPACE the work folder of the settings counts (the web interface writes it there).
if defined BAM_APP_WORKSPACE goto :ws_known
set "PYTHONIOENCODING=utf-8"
set "WSTMP=!TEMP!\bam_ws_!RANDOM!.tmp"
"!PY!" -c "from bam_app import settings; print(settings.load().get('workspace',''))" <nul >"!WSTMP!" 2>nul
set "WSV="
if exist "!WSTMP!" set /p WSV=<"!WSTMP!"
del "!WSTMP!" >nul 2>nul
if defined WSV set "WS=!WSV!"
if defined WSV call :clean WS
:ws_known
if not exist "!WS!\projects" mkdir "!WS!\projects"
if not exist "!WS!\profiles" mkdir "!WS!\profiles"
if not exist "!WS!\projects" goto :no_workspace
set "EMPTY=0"

rem ---------------------------------------------------------------- Menü
:menu
set "LEVEL="
set /p LEVEL=<"!MARK!"
set "LEVEL2="
for /f "usebackq skip=1 delims=" %%L in ("!MARK!") do if not defined LEVEL2 set "LEVEL2=%%L"
echo(
echo ======================================================================
echo   BAM Data Store - Variante 3 (App, Baustufe 1: Kommandozeile)
echo ======================================================================
echo   Arbeitsordner: !WS!
echo   Projekte:
set "COUNT=0"
set "ONLY="
for /d %%D in ("!WS!\projects\*") do if exist "%%D\project.yaml" (
    set /a COUNT+=1
    set "ONLY=%%~nxD"
    echo     - %%~nxD
)
if "!COUNT!"=="0" echo     noch keine
if "!LEVEL!"=="kern" echo   Hinweis: Es fehlen Zusatzpakete. Punkt 6 versucht die Installation erneut.
if "!LEVEL2!"=="teilweise" echo   Hinweis: Es fehlen Zusatzpakete. Punkt 6 versucht die Installation erneut.
echo(
echo   1  Projekt fortsetzen
echo   2  Neues Projekt anlegen
echo   3  KI-Anbieter prüfen
echo   4  Arbeitsordner im Explorer öffnen
echo   5  Eingabeaufforderung mit der App öffnen, für weitere Befehle
echo   6  Installation erneuern
echo   0  Beenden
echo(
set "CHOICE="
set /p "CHOICE=Ihre Wahl: "
call :clean CHOICE
if not defined CHOICE goto :empty_choice
set "EMPTY=0"
if "!CHOICE!"=="1" goto :run
if "!CHOICE!"=="2" goto :new
if "!CHOICE!"=="3" goto :doctor
if "!CHOICE!"=="4" goto :explorer
if "!CHOICE!"=="5" goto :prompt
if "!CHOICE!"=="6" goto :reinstall
if "!CHOICE!"=="0" goto :end
echo Bitte eine der Ziffern eingeben.
goto :menu

:empty_choice
rem A closed input (no keyboard) would loop for ever.
set /a EMPTY+=1
if !EMPTY! GEQ 3 goto :end
goto :menu

:run
if "!COUNT!"=="0" echo Es gibt noch kein Projekt. Legen Sie zuerst eines an, Punkt 2.
if "!COUNT!"=="0" goto :menu
set "NAME=!ONLY!"
if not "!COUNT!"=="1" set "NAME="
if not "!COUNT!"=="1" set /p "NAME=Name des Projekts: "
call :clean NAME
if not defined NAME goto :menu
echo(
"!PY!" -m bam_app --workspace "!WS!" run "!NAME!"
goto :menu

:new
echo(
echo Neues Projekt. Eine leere Eingabe bricht ab.
echo(
echo Kurzname: Kleinbuchstaben, Ziffern und Unterstrich, beginnt mit einem Buchstaben.
set "NAME="
set /p "NAME=Kurzname, z. B. fb72_schwingversuch: "
call :clean NAME
if not defined NAME goto :menu
set "TITLE="
set /p "TITLE=Titel auf Deutsch: "
call :clean TITLE
if not defined TITLE goto :menu
set "TITLE_EN="
set /p "TITLE_EN=Titel auf Englisch: "
call :clean TITLE_EN
if not defined TITLE_EN goto :menu
set "DIVISION="
set /p "DIVISION=Fachbereich, z. B. FB 7.2: "
call :clean DIVISION
if not defined DIVISION goto :menu
echo Adresse der openBIS-Instanz, z. B. https://playground.datastore.bam.de
set "INSTANCE="
set /p "INSTANCE=Instanz: "
call :clean INSTANCE
if not defined INSTANCE goto :menu
set "SPACE="
set /p "SPACE=Space in openBIS, z. B. FB_72: "
call :clean SPACE
if not defined SPACE goto :menu
set "PROJECT="
set /p "PROJECT=Code des Projekts in openBIS, z. B. WELDED_FATIGUE: "
call :clean PROJECT
if not defined PROJECT goto :menu
echo(
"!PY!" -m bam_app --workspace "!WS!" new "!NAME!" --title "!TITLE!" --title-en "!TITLE_EN!" --division "!DIVISION!" --instance "!INSTANCE!" --space "!SPACE!" --project "!PROJECT!"
if errorlevel 1 goto :menu
echo(
echo Inventar-Projekte tragen Sie bei Bedarf in project.yaml des Projekts ein.
echo Weiter mit Punkt 1.
goto :menu

:doctor
echo(
"!PY!" -m bam_app doctor
echo(
echo Ein Probelauf mit einer kleinen Aufgabe: Punkt 5, dann
echo   python -m bam_app doctor --try claude_cli
echo Statt claude_cli auch vibe_cli, api_anthropic oder api_openai.
goto :menu

:explorer
start "" explorer "!WS!"
goto :menu

:prompt
echo(
echo Es öffnet sich ein zweites Fenster im Arbeitsordner. Dort z. B.:
echo   python -m bam_app --help
echo   python -m bam_app run NAME --provider api_openai
start "BAM Data Store - Variante 3" /d "!WS!" cmd /k call "!VENV!\Scripts\activate.bat"
goto :menu

:reinstall
del "!MARK!" >nul 2>nul
call :install
if not exist "!MARK!" goto :install_failed
goto :menu

rem ---------------------------------------------------------------- Unterprogramme
:find_python
set "BASEPY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" <nul >nul 2>nul
if not errorlevel 1 set "BASEPY=py -3"
if defined BASEPY goto :eof
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" <nul >nul 2>nul
if not errorlevel 1 set "BASEPY=python"
goto :eof

:install
echo Pakete werden installiert ...
echo(
"!PY!" -m pip install --disable-pip-version-check -e "!ROOT!\app[!EXTRAS!]" <nul
if errorlevel 1 goto :install_core
call :write_marker voll
goto :eof
:install_core
echo(
echo Nicht alle Zusatzpakete ließen sich installieren. Es wird nur das Nötigste installiert.
echo(
"!PY!" -m pip install --disable-pip-version-check -e "!ROOT!\app[web,keys]" <nul
if errorlevel 1 goto :eof
call :write_marker kern
goto :eof

:get_hash
rem HASH = sha256 of app\pyproject.toml (lower case hex, as the launcher writes it); empty when certutil is missing
rem or fails.
set "HASH="
for /f "skip=1 delims=" %%H in ('certutil -hashfile "!ROOT!\app\pyproject.toml" SHA256 ^<nul 2^>nul') do if not defined HASH set "HASH=%%H"
if not defined HASH goto :eof
set "HASH=!HASH: =!"
if not "!HASH:~64!"=="" set "HASH="
if defined HASH if "!HASH:~63!"=="" set "HASH="
if not defined HASH goto :eof
echo(!HASH!| findstr /r /x "[0-9a-f]*" >nul
if errorlevel 1 set "HASH="
goto :eof

:write_marker
rem Same marker as start_app.bat (the launcher): line 1 the sha256 of app\pyproject.toml, line 2 "teilweise" after an
rem install without the optional packages, then root=<folder of the app>. %1 is voll or kern. Without a usable hash
rem the old words voll/kern are written, which only costs one reinstall in the launcher.
call :get_hash
if not defined HASH goto :marker_plain
>"!MARK!" echo !HASH!
if "%~1"=="kern" >>"!MARK!" echo teilweise
>>"!MARK!" echo root=!ROOT!
goto :eof
:marker_plain
>"!MARK!" echo %~1
goto :eof

:clean
rem %1 is the NAME of a variable: no quotes, no blanks or backslashes at the ends (a backslash before the closing
rem quote of an argument would swallow the quote).
set "V=!%~1!"
if not defined V goto :clean_done
set "V=!V:"=!"
:clean_trim
if not defined V goto :clean_done
if "!V:~-1!"==" " set "V=!V:~0,-1!"
if not defined V goto :clean_done
if "!V:~-1!"=="\" set "V=!V:~0,-1!"
if not defined V goto :clean_done
if "!V:~0,1!"==" " set "V=!V:~1!"
if not defined V goto :clean_done
if "!V:~-1!"==" " goto :clean_trim
if "!V:~-1!"=="\" goto :clean_trim
if "!V:~0,1!"==" " goto :clean_trim
:clean_done
set "%~1=!V!"
goto :eof

rem ---------------------------------------------------------------- Fehler
:wrong_place
echo Diese Datei muss im Ordner der App liegen, neben dem Ordner app.
echo Gesucht wurde: !ROOT!\app\pyproject.toml
goto :stop

:no_python
echo Es wurde kein Python ab Version 3.11 gefunden.
echo Bitte Python installieren, z. B. über das Softwareportal oder von python.org, und diese Datei erneut starten.
goto :stop

:venv_failed
echo Die Umgebung ließ sich nicht anlegen: !VENV!
goto :stop

:install_failed
echo(
echo Die Installation ist nicht gelungen. Häufige Ursachen:
echo   - kein Zugang zum Paketverzeichnis, z. B. weil der Proxy nicht eingestellt ist
echo   - das Python, mit dem die Umgebung angelegt wurde, gibt es nicht mehr: dann den Ordner
echo     !VENV!
echo     löschen und diese Datei erneut starten
goto :stop

:no_workspace
echo Der Arbeitsordner ließ sich nicht anlegen: !WS!
echo Einen anderen Ordner wählen: die Umgebungsvariable BAM_APP_WORKSPACE setzen.
goto :stop

:stop
echo(
pause

:end
if defined OLDCP chcp !OLDCP! <nul >nul
endlocal
endlocal
exit /b 0

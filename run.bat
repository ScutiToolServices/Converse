@echo off
setlocal DisableDelayedExpansion
REM Starts the Converse service on port 29405 (syncs .venv with uv on each run).
REM LABEL: Converse Service
REM DESCRIPTION: Voice agent MCP server for Citadel and Ember.
cd /d "%~dp0" || exit /b 1
if /i "%~1"=="run" goto run
if /i "%~1"=="docker" goto run_docker
if /i "%~1"=="reset" goto reset
if /i "%~1"=="deploy" goto deploy
if /i "%~1"=="release" goto release

:menu
echo.
echo Converse
echo.
echo   1  Run here ^(local^)
echo   2  Run in Docker
echo   3  Deploy ^(publish code, push .env^)
echo   4  Publish a release
echo   5  Reset the admin password
echo   Q  Quit
echo.
choice /c 12345Q /n /m "What do you want to do? "
if errorlevel 255 exit /b 1
if errorlevel 6 exit /b 0
if errorlevel 5 goto reset
if errorlevel 4 goto release
if errorlevel 3 goto deploy
if errorlevel 2 goto run_docker
if not errorlevel 1 exit /b 1
goto run

:run
echo Running Converse locally...
set "UV_CACHE_DIR=D:/.uv-cache"
uv sync --python 3.12 --extra service --extra builtin
if errorlevel 1 (
    echo uv sync failed. Install uv: winget install astral-sh.uv
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m scuti_converse.service --dotenv
set "RC=%errorlevel%"
pause
exit /b %RC%

:run_docker
echo Running Converse in Docker...
docker compose up -d --build
set "RC=%errorlevel%"
pause
exit /b %RC%

:reset
echo   1  The local service ^(.data^)
echo   2  The Docker service
choice /c 12 /n /m "Which one? "
if errorlevel 2 (
    docker compose exec converse python -m scuti_converse.service.reset_password
) else (
    uv run --no-sync python -m scuti_converse.service.reset_password --dotenv
)
pause
exit /b 0

rem ---- Deploy: publish code to the live branch or explicitly transfer .env to the server over SSH.
rem The server refuses root over ssh, so we log in as a normal user. If the copy cannot write,
rem option 6 copies the one-time "chown" command and opens the server's web terminal (root shell).
rem The service runs from its own docker-compose.yml in the deploy folder, with .env beside it.
rem Override the target: set DEPLOY_HOST / DEPLOY_DIR / DEPLOY_WEB_PORT before running, or put KEY=VALUE lines in the
rem git-ignored tools\deploy.local.ini (copy tools\deploy.local.example.ini) so the address stays out of the repository.
:deploy
if exist "tools\deploy.local.ini" for /f "usebackq eol=# tokens=1,* delims==" %%A in ("tools\deploy.local.ini") do (
    if /i "%%A"=="DEPLOY_HOST" set "DEPLOY_HOST=%%B"
    if /i "%%A"=="DEPLOY_DIR" set "DEPLOY_DIR=%%B"
    if /i "%%A"=="DEPLOY_WEB_PORT" set "DEPLOY_WEB_PORT=%%B"
)
if not defined DEPLOY_HOST set "DEPLOY_HOST=lex@scutiserver1.local"
if not defined DEPLOY_DIR set "DEPLOY_DIR=/media/ZimaOS-HD/Apps/ToolServices/Converse"
if not defined DEPLOY_WEB_PORT set "DEPLOY_WEB_PORT=7681"

:d_menu
echo.
echo Target: "%DEPLOY_HOST%:%DEPLOY_DIR%"
echo.
echo   1  Publish code to the live branch
echo   2  Push .env to the server
echo   3  Both ^(publish, then push^)
echo   4  Preview publish ^(dry run^)
echo   5  Preview push ^(dry run^)
echo   6  Fix server folder permissions ^(chown helper^)
echo   Q  Quit
echo.
choice /c 123456Q /n /m "What do you want to do? "
set "PICK=%errorlevel%"
if %PICK%==7 exit /b 0
if %PICK%==0 exit /b 1
if %PICK%==255 exit /b 1
if %PICK%==1 call :d_publish
if %PICK%==2 call :d_push
if %PICK%==3 call :d_publish && call :d_push
if %PICK%==4 call :d_publish --dry-run
if %PICK%==5 call :d_push --dry-run
if %PICK%==6 call :d_fixperms
goto d_menu

rem :d_publish [--dry-run]
:d_publish
py -3 "tools\publish_live.py" %*
if errorlevel 1 (echo Publish failed. & exit /b 1)
if /i not "%~1"=="--dry-run" call :d_reminder "Code is on the live branch. On the server:" "git pull"
exit /b 0

rem :d_push [--dry-run]
:d_push
if not exist ".env" (echo No local .env to send. & exit /b 1)
if /i "%~1"=="--dry-run" (echo Would transfer .env over SSH. & exit /b 0)
echo Transferring .env over SSH.
scp -- ".env" "%DEPLOY_HOST%:%DEPLOY_DIR%/.env"
if errorlevel 1 (
    echo.
    echo FAILED. Nothing may have been copied. Check the error above.
    echo If it says Permission denied, press Y to run the chown helper, then run this option again.
    choice /c YN /n /m "Run the chown helper now? "
    if errorlevel 1 if not errorlevel 2 call :d_fixperms
    exit /b 1
)
echo Done.
call :d_reminder ".env is on the server. In the web terminal:" "docker compose up -d --build" "(run git pull here first if the code changed)"
exit /b 0

rem The server's ssh user cannot chown by itself; root only exists in the web terminal.
rem Copies the command to the clipboard and opens that terminal: paste, Enter.
:d_fixperms
set "SVHOST="
for /f "tokens=1,2 delims=@" %%U in ("%DEPLOY_HOST%") do (set "SVUSER=%%U" & set "SVHOST=%%V")
if not defined SVHOST (echo Set DEPLOY_HOST to user@host for this helper. & exit /b 1)
echo Copying the chown command to the clipboard:
powershell -NoProfile -Command "$q = [string][char]39; $escape = $q + [char]34 + $q + [char]34 + $q; $command = 'chown -R -- ' + $q + $env:SVUSER.Replace($q, $escape) + $q + ' ' + $q + $env:DEPLOY_DIR.Replace($q, $escape) + $q; Set-Clipboard -Value $command -ErrorAction Stop; Write-Output $command"
if errorlevel 1 exit /b 1
echo.
echo Opening http://%SVHOST%:%DEPLOY_WEB_PORT%/ ^(root shell^). Paste the command there and press Enter.
start "" "http://%SVHOST%:%DEPLOY_WEB_PORT%/"
exit /b 0

rem :d_reminder <heading> <command> [note]
:d_reminder
echo.
echo ---- NEXT ON THE SERVER ----
echo %~1
echo   cd -- "%DEPLOY_DIR%"
set "SHOWCMD=%~2"
echo   %SHOWCMD%
if not "%~3"=="" echo   %~3
echo ----------------------------
exit /b 0

rem ---- Release: the dry run builds both parts (wheel and service ZIP) and pushes nothing.
:release
py -3 "tools\publish_live.py" --release --dry-run || (pause & exit /b 1)
choice /m "Publish this release to GitHub"
if errorlevel 255 exit /b 1
if errorlevel 2 exit /b 0
if not errorlevel 1 exit /b 1
py -3 "tools\publish_live.py" --release || (pause & exit /b 1)
echo Releases: https://github.com/ScutiToolServices/Converse/releases
pause
exit /b 0

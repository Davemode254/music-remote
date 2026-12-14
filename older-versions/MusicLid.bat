@echo off
setlocal EnableDelayedExpansion
title Music Lid Switch
set "SAVE=%LOCALAPPDATA%\MusicLid.txt"
set "KEY=SCHEME_CURRENT SUB_BUTTONS LIDACTION"

if exist "%SAVE%" goto OFF

rem ---- Turn ON: remember current lid settings, then "Do nothing" ----
for /f "delims=" %%L in ('powercfg /qh %KEY% ^| findstr "0x"') do (
    for %%T in (%%L) do set "LAST=%%T"
    set "AC=!DC!"
    set "DC=!LAST!"
)
if not defined AC goto FAIL
> "%SAVE%" echo !AC! !DC!

powercfg /setacvalueindex %KEY% 0 || goto UNDO
powercfg /setdcvalueindex %KEY% 0 || goto UNDO
powercfg /setactive SCHEME_CURRENT || goto UNDO
echo.
echo  MUSIC MODE ON - you can close the lid, the music keeps playing.
echo  Run this file again to get normal sleep back.
goto END

:OFF
rem ---- Turn OFF: restore the saved settings ----
for /f "usebackq tokens=1,2" %%a in ("%SAVE%") do (
    set /a AC=%%a
    set /a DC=%%b
)
powercfg /setacvalueindex %KEY% !AC! || goto FAIL
powercfg /setdcvalueindex %KEY% !DC! || goto FAIL
powercfg /setactive SCHEME_CURRENT || goto FAIL
del "%SAVE%"
echo.
echo  MUSIC MODE OFF - your old lid setting is back.
goto END

:UNDO
del "%SAVE%"
:FAIL
echo.
echo  Could not change the setting. Right-click this file and
echo  choose "Run as administrator".

:END
echo.
pause

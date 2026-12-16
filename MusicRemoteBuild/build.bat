@echo off
cd /d "%~dp0"
py -m pip install pyinstaller pystray pillow pycaw winrt-Windows.Media.Control winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams || goto fail
py -m PyInstaller --noconfirm --clean --onedir --windowed --name MusicRemote ^
  --collect-all winrt --collect-all comtypes --hidden-import pystray._win32 --hidden-import PIL._tkinter_finder ^
  --hidden-import winrt.windows.media.control --hidden-import winrt.windows.storage.streams ^
  --hidden-import winrt.windows.foundation --hidden-import winrt.windows.foundation.collections ^
  MusicRemote.pyw || goto fail
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
  echo App built in dist\MusicRemote. Install Inno Setup 6, then run this again for the installer.
  goto end
)
"%ISCC%" installer.iss || goto fail
echo Installer is in the Output folder.
goto end
:fail
echo Build failed. Copy the red text above.
:end
pause

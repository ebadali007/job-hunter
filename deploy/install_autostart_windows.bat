@echo off
echo ==============================================================
echo Installing Global Job Hunter into Windows Startup...
echo ==============================================================

for %%I in ("%~dp0..") do set "REPO_DIR=%%~fI"
set "STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "SHORTCUT=%STARTUP_DIR%\JobHunterAutostart.lnk"
set "VBS_TARGET=%REPO_DIR%\deploy\run_silent.vbs"

powershell -Command "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%SHORTCUT%'); $s.TargetPath = 'wscript.exe'; $s.Arguments = '\"%VBS_TARGET%\"'; $s.WorkingDirectory = '%REPO_DIR%'; $s.Save()"

echo.
echo [SUCCESS] Job Hunter added to Windows Startup for: %REPO_DIR%
echo It will now run automatically in the background whenever your PC boots up.
echo.
pause

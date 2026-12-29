@echo off
echo ==============================================================
echo Installing Daily Scheduled Task (09:07 AM + 09:07 PM PKT)
echo ==============================================================

for %%I in ("%~dp0..") do set "REPO_DIR=%%~fI"
set "RUNNER=%REPO_DIR%\scripts\run_local_autonomous.ps1"

schtasks /Create /TN "JobHunterDailyMorning" /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"%RUNNER%\"" /SC DAILY /ST 09:07 /F
schtasks /Create /TN "JobHunterDailyNight" /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"%RUNNER%\"" /SC DAILY /ST 21:07 /F

echo.
echo [SUCCESS] Scheduled tasks JobHunterDailyMorning (09:07) and JobHunterDailyNight (21:07) registered!
pause

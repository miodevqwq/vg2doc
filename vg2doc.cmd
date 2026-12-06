@echo off
setlocal
pushd "%~dp0"
".venv\Scripts\python.exe" -m vg2doc %*
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%

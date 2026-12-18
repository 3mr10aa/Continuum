@echo off
rem Continuum: one thing to double-click. Starts the engine, waits until it answers,
rem then opens the shell against it. Nothing outside this folder is touched.
setlocal
set "APP=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%APP%launcher.ps1"
if errorlevel 1 pause

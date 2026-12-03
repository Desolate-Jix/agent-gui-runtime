@echo off
call "%~dp0runtime\scripts\start_learning_preview.cmd" --mode agent %*
exit /b %ERRORLEVEL%

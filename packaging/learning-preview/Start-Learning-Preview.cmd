@echo off
call "%~dp0runtime\scripts\start_learning_preview.cmd" --mode studio %*
exit /b %ERRORLEVEL%

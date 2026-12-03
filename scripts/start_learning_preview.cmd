@echo off
setlocal
set "preview_bundle=%~dp0..\.."
if defined AGENT_GUI_PREVIEW_PYTHON (
  set "preview_python=%AGENT_GUI_PREVIEW_PYTHON%"
) else if exist "%preview_bundle%\.venv-agent\Scripts\python.exe" (
  set "preview_python=%preview_bundle%\.venv-agent\Scripts\python.exe"
) else (
  set "preview_python=python"
)
"%preview_python%" -I -B -X utf8 "%~dp0start_learning_preview.py" %*
set "preview_result=%ERRORLEVEL%"
if not "%preview_result%"=="0" (
  echo.
  echo Learning preview did not start. See docs\FUNCTION_LEARNING_PREVIEW.md or .zh-CN.md.
  echo No dependencies were downloaded or installed.
  pause
)
exit /b %preview_result%

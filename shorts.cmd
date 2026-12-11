@echo off
rem usage: shorts run input.mp4 --clips 5 --min 20 --max 60
"%USERPROFILE%\.venvs\shorts_tool\Scripts\python.exe" "%~dp0main.py" %*

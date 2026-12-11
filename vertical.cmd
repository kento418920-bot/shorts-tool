@echo off
rem usage: vertical clip.mp4 [clip2.mp4 ...] [--layout auto]
"%USERPROFILE%\.venvs\shorts_tool\Scripts\python.exe" "%~dp0vertical.py" %*

@echo off
rem usage: subs make video.mp4 --style pop --position center
"%USERPROFILE%\.venvs\shorts_tool\Scripts\python.exe" "%~dp0subs.py" %*

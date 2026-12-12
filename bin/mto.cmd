@echo off
if defined MTO_PYTHON (set "MTO_PY=%MTO_PYTHON%") else (set "MTO_PY=python")
"%MTO_PY%" "%~dp0..\engine\mto_main.py" %*

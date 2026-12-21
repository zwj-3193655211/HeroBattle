@echo off
rem HeroBattle - one-click training loop: pick a protagonist checkpoint, freeze pool sparring models, train and report
rem After each round the script asks what to do next (continue training / reselect / view report / exit).
cd /d "%~dp0"
if defined HEROBATTLE_PYTHON goto use_env
if exist "D:\mycuda\envs\mycuda\python.exe" goto use_mycuda
python sim\quick_train.py %*
goto done
:use_mycuda
"D:\mycuda\envs\mycuda\python.exe" sim\quick_train.py %*
goto done
:use_env
"%HEROBATTLE_PYTHON%" sim\quick_train.py %*
:done
if errorlevel 1 pause

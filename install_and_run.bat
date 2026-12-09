@echo off
chcp 65001 >nul
cd /d "%~dp0"

:: Запрос прав администратора для доступа к датчикам температуры CPU в Windows WMI
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo Запрос прав администратора для считывания датчиков температуры CPU...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs" >nul 2>&1
  if %errorlevel% equ 0 exit /b 0
)

for /f %%i in ('powershell -NoProfile -Command "Get-Random -Minimum 100000 -Maximum 1000000"') do set MONITOR_PIN=%%i
echo PIN для этого запуска: %MONITOR_PIN%
echo Установка компонентов PC Phone Monitor...
py -m pip install -r requirements.txt
if errorlevel 1 (
  echo Не удалось установить основные зависимости. Проверь Python и интернет.
  pause
  exit /b 1
)
echo Установка компонентов аудиовизуализатора (необязательно)...
py -m pip install -r requirements-audio.txt
if errorlevel 1 echo Визуализатор отключён: аудиобиблиотеки установить не удалось.
echo.
echo Запуск PC Phone Monitor Plus...
py app.py
pause

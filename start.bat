@echo off
rem Inicia o Legere Bot usando o venv local (cria se ainda nao existir).
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [Legere Bot] Criando ambiente virtual em .venv ...
    py -3 -m venv .venv || python -m venv .venv
    if errorlevel 1 goto :error
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto :error
)

if not exist ".env" (
    echo [Legere Bot] Arquivo .env nao encontrado. Copiando .env.example...
    copy /y ".env.example" ".env" >nul
    echo [Legere Bot] Edite o arquivo .env e coloque o DISCORD_TOKEN antes de continuar.
    goto :error
)

".venv\Scripts\python.exe" bot.py
goto :eof

:error
echo [Legere Bot] Nao foi possivel iniciar. Veja as mensagens acima.
pause
exit /b 1

# Inicia o Legere Bot usando o venv local (cria se ainda nao existir).
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "[Legere Bot] Criando ambiente virtual em .venv ..."
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv .venv } else { python -m venv .venv }
    & $python -m pip install --upgrade pip
    & $python -m pip install -r requirements.txt
}

if (-not (Test-Path (Join-Path $PSScriptRoot ".env"))) {
    Copy-Item (Join-Path $PSScriptRoot ".env.example") (Join-Path $PSScriptRoot ".env")
    Write-Warning "[Legere Bot] .env criado a partir de .env.example. Coloque seu DISCORD_TOKEN e rode de novo."
    exit 1
}

& $python (Join-Path $PSScriptRoot "bot.py")

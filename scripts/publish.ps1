<#
.SYNOPSIS
Publica o Legere Bot em um repositorio publico no GitHub e ativa o GitHub Pages em /docs.

.DESCRIPTION
Nao requer gh CLI. Pede um Personal Access Token (PAT) do GitHub de forma segura (ou usa a
variavel de ambiente GITHUB_TOKEN, ou -UseStoredCredential para reaproveitar a credencial ja
salva no Windows pelo GitHub Desktop / Git Credential Manager). O token NUNCA e salvo em
arquivo nem gravado no git config.

O site em /docs e publicado pelo GitHub Pages configurado com origem no branch main, pasta
/docs (que contem .nojekyll). Com o GitHub Actions disponivel, o Pages usa o build interno;
se o Actions estiver desabilitado (por exemplo, runners presos em fila), o .nojekyll faz o
Pages publicar os arquivos estaticos diretamente. O script configura essa origem via API.

Escopos necessarios:
  - Classic PAT: "repo" (e "workflow" se quiser enviar .github/workflows).
  - Fine-grained PAT: Contents (read/write), Administration (read/write) e Pages (read/write)
    no repositorio (ou na conta, se for criar um novo).

Exemplos:
  .\scripts\publish.ps1
  .\scripts\publish.ps1 -UseStoredCredential
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\publish.ps1 -UseStoredCredential
#>
[CmdletBinding()]
param(
    [string]$RepoName = "ttsbot-free",
    [string]$Description = "Legere Bot: clone gratuito em Python do Discord TTS Bot (Edge Neural, gTTS, eSpeak, SQLite, limites ilimitados) + site OAuth2 e painel admin criptografado no GitHub Pages",
    [switch]$SkipPages,
    [switch]$UseStoredCredential
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repoRoot

function Fail([string]$Message) {
    Write-Host ""
    Write-Host "[erro] $Message" -ForegroundColor Red
    exit 1
}

function Get-ErrorBody($ErrorRecord) {
    try {
        if ($ErrorRecord.ErrorDetails -and $ErrorRecord.ErrorDetails.Message) {
            return $ErrorRecord.ErrorDetails.Message
        }
        $stream = $ErrorRecord.Exception.Response.GetResponseStream()
        if ($stream) {
            $reader = New-Object System.IO.StreamReader($stream)
            return $reader.ReadToEnd()
        }
    } catch { }
    return ""
}

# ------------------------------------------------------------------ pre-checks
$git = Get-Command git -ErrorAction SilentlyContinue
if (-not $git) { Fail "git nao encontrado no PATH." }
if (-not (Test-Path (Join-Path $repoRoot "bot.py"))) { Fail "Rode este script de dentro do repositorio do Legere Bot." }
if (-not (Test-Path (Join-Path $repoRoot ".git"))) { Fail "O repositorio git ainda nao foi inicializado em $repoRoot." }

# Garante que nada sigiloso esta rastreado pelo git (.env.example e o modelo publico).
$tracked = & git ls-files
$sensitive = $tracked | Where-Object {
    $_ -eq ".env" -or
    ($_ -like ".env.*" -and $_ -ne ".env.example") -or
    $_ -eq "data" -or $_ -like "data/*" -or
    $_ -eq ".venv" -or $_ -like ".venv/*"
}
if ($sensitive) { Fail "Arquivo sensivel rastreado pelo git: $($sensitive -join ', '). Remova-o antes de publicar." }

# ----------------------------------------------------------------------- token
$token = $env:GITHUB_TOKEN
if ([string]::IsNullOrWhiteSpace($token) -and $UseStoredCredential) {
    # Reutiliza a credencial do GitHub ja salva no Windows (ex.: GitHub Desktop / Git Credential Manager).
    $oldPrompt = $env:GIT_TERMINAL_PROMPT
    $oldInteractive = $env:GCM_INTERACTIVE
    $env:GIT_TERMINAL_PROMPT = "0"
    $env:GCM_INTERACTIVE = "never"
    $credLines = @("protocol=https", "host=github.com", "") | & git credential fill 2>$null
    $env:GIT_TERMINAL_PROMPT = $oldPrompt
    $env:GCM_INTERACTIVE = $oldInteractive
    $credUser = ($credLines | Where-Object { $_ -like "username=*" } | Select-Object -First 1) -replace "^username=", ""
    $credPass = ($credLines | Where-Object { $_ -like "password=*" } | Select-Object -First 1) -replace "^password=", ""
    if ($credPass) {
        $token = $credPass
        Write-Host "[info] Usando a credencial do GitHub salva nesta maquina (conta: $credUser)." -ForegroundColor Cyan
    }
}
if ([string]::IsNullOrWhiteSpace($token)) {
    $secure = Read-Host "Cole seu GitHub PAT (a entrada fica oculta)" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $token = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}
$token = "$token".Trim()
if ([string]::IsNullOrWhiteSpace($token)) { Fail "Token vazio." }

$headers = @{
    "Authorization"        = "Bearer $token"
    "Accept"               = "application/vnd.github+json"
    "X-GitHub-Api-Version" = "2022-11-28"
    "User-Agent"           = "ttsbot-free-publish-script"
}

# ------------------------------------------------------------------- who am I
try {
    $user = Invoke-RestMethod -Uri "https://api.github.com/user" -Headers $headers -Method Get
} catch {
    Fail "Nao foi possivel autenticar com o GitHub (token invalido ou sem internet). Detalhe: $(Get-ErrorBody $_)"
}
$login = $user.login
Write-Host "[ok] Autenticado como $login" -ForegroundColor Green

# ------------------------------------------------------------------ repo
$repoExists = $false
try {
    $existing = Invoke-RestMethod -Uri "https://api.github.com/repos/$login/$RepoName" -Headers $headers -Method Get
    $repoExists = $true
    if ($existing.owner.login -ne $login) { Fail "O repositorio $RepoName pertence a $($existing.owner.login), nao a $login." }
    Write-Host "[info] Repositorio $login/$RepoName ja existe; continuando." -ForegroundColor Yellow
} catch {
    $body = Get-ErrorBody $_
    $status = $null
    if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode }
    if ($status -ne 404 -and $body -notmatch '"status":"404"' -and $body -notmatch "Not Found") {
        Fail "Erro ao consultar o repositorio: $body"
    }
}

if (-not $repoExists) {
    $payload = @{
        name        = $RepoName
        description = $Description
        private     = $false
        has_issues  = $true
        has_wiki    = $false
        auto_init   = $false
    } | ConvertTo-Json -Depth 4
    try {
        $created = Invoke-RestMethod -Uri "https://api.github.com/user/repos" -Headers $headers -Method Post -Body $payload -ContentType "application/json; charset=utf-8"
        Write-Host "[ok] Repositorio publico criado: $($created.html_url)" -ForegroundColor Green
    } catch {
        Fail "Nao foi possivel criar o repositorio (o PAT tem escopo 'repo' / Administration?). Detalhe: $(Get-ErrorBody $_)"
    }
}

# --------------------------------------------------------------------- push
$remoteUrl = "https://github.com/$login/$RepoName.git"
$remotes = @(& git remote)
if ($remotes -contains "origin") {
    & git remote set-url origin $remoteUrl
} else {
    & git remote add origin $remoteUrl
}
if ($LASTEXITCODE -ne 0) { Fail "Falha ao configurar o remote origin." }

$branch = (& git rev-parse --abbrev-ref HEAD).Trim()
if ($branch -ne "main") {
    Write-Host "[info] Branch atual: $branch (recomendado: main para o GitHub Pages)."
}

$basic = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("x-access-token:$token"))
$oldPrompt = $env:GIT_TERMINAL_PROMPT
$env:GIT_TERMINAL_PROMPT = "0"
Write-Host "[info] Enviando branch $branch para $remoteUrl ..."
& git -c "http.extraHeader=AUTHORIZATION: basic $basic" push -u origin $branch
$pushExit = $LASTEXITCODE
$env:GIT_TERMINAL_PROMPT = $oldPrompt
$basic = $null
if ($pushExit -ne 0) {
    Fail "Falha no git push. Verifique se o PAT permite escrita em Contents (escopo 'repo' / 'workflow' para classic)."
}
Write-Host "[ok] Push concluido." -ForegroundColor Green

# -------------------------------------------------------------------- Pages
$siteUrl = "https://$login.github.io/$RepoName/"
if (-not $SkipPages) {
    $headHeaders = @{
        "Authorization"        = "Bearer $token"
        "Accept"               = "application/vnd.github+json"
        "X-GitHub-Api-Version" = "2022-11-28"
        "User-Agent"           = "ttsbot-free-publish-script"
    }
    # Pages com origem no branch main / pasta docs. O docs/.nojekyll permite o deploy
    # estatico direto quando o GitHub Actions esta desabilitado/indisponivel.
    $pagesPayload = @{ source = @{ branch = "main"; path = "/docs" } } | ConvertTo-Json -Depth 4
    try {
        Invoke-RestMethod -Uri "https://api.github.com/repos/$login/$RepoName/pages" -Headers $headHeaders -Method Post -Body $pagesPayload -ContentType "application/json; charset=utf-8" | Out-Null
        Write-Host "[ok] GitHub Pages ativado em main:/docs" -ForegroundColor Green
    } catch {
        $detail = Get-ErrorBody $_
        $statusCode = $null
        if ($_.Exception.Response) { $statusCode = [int]$_.Exception.Response.StatusCode }
        if ($detail -match "already exists" -or $statusCode -eq 409 -or $statusCode -eq 422) {
            try {
                Invoke-RestMethod -Uri "https://api.github.com/repos/$login/$RepoName/pages" -Headers $headHeaders -Method Put -Body $pagesPayload -ContentType "application/json; charset=utf-8" | Out-Null
                Write-Host "[ok] GitHub Pages configurado em main:/docs" -ForegroundColor Green
            } catch {
                Write-Host "[aviso] Nao foi possivel atualizar o Pages pela API: $(Get-ErrorBody $_)" -ForegroundColor Yellow
            }
        } else {
            Write-Host "[aviso] Nao foi possivel ativar o Pages pela API (PAT sem permissao de Pages?)." -ForegroundColor Yellow
            Write-Host "        Ative manualmente: Settings > Pages > Deploy from a branch > main > /docs > Save." -ForegroundColor Yellow
        }
    }

    # Homepage do repositorio (best effort).
    try {
        $patch = @{ homepage = $siteUrl; description = $Description } | ConvertTo-Json -Depth 3
        Invoke-RestMethod -Uri "https://api.github.com/repos/$login/$RepoName" -Headers $headHeaders -Method Patch -Body $patch -ContentType "application/json; charset=utf-8" | Out-Null
    } catch { }
}

Write-Host ""
Write-Host "==============================================================" -ForegroundColor Cyan
Write-Host " Repositorio : https://github.com/$login/$RepoName"
Write-Host " Site (Pages): $siteUrl"
Write-Host ""
Write-Host " Falta 1 passo manual no Discord Developer Portal:" -ForegroundColor Yellow
Write-Host "   1) https://discord.com/developers/applications/1587907732684410983/oauth2"
Write-Host "   2) Em 'Redirects', adicione exatamente:  $siteUrl"
Write-Host "   3) Salve e abra o site para testar o login com o Discord."
Write-Host "==============================================================" -ForegroundColor Cyan
exit 0

param(
    [string]$WheelPath = "",
    [string]$Tag = "latest",
    [string]$Repo = "meteoritel/aseprite-mcp",
    [string]$PythonVersion = "3.13",
    [switch]$SkipCheck
)

$ErrorActionPreference = "Stop"

try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch {
}

function Add-ToSessionPath {
    param([string]$Directory)
    if ([string]::IsNullOrWhiteSpace($Directory)) {
        return
    }
    if (-not (Test-Path -LiteralPath $Directory -PathType Container)) {
        return
    }
    $entries = $env:Path -split ";"
    if ($entries -notcontains $Directory) {
        $env:Path = "$Directory;$env:Path"
    }
}

function Resolve-UvExecutable {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    $candidates = @(
        (Join-Path $env:USERPROFILE ".local\bin\uv.exe"),
        (Join-Path $env:USERPROFILE ".cargo\bin\uv.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            Add-ToSessionPath (Split-Path -Parent $candidate)
            return $candidate
        }
    }
    return $null
}

function Resolve-CliExecutable {
    $localBin = Join-Path $env:USERPROFILE ".local\bin\aseprite-mcp.exe"
    if (Test-Path -LiteralPath $localBin -PathType Leaf) {
        return $localBin
    }
    $cmd = Get-Command aseprite-mcp -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    return $null
}

Write-Host "==> Aseprite MCP Windows Installer / Updater" -ForegroundColor Cyan

$uvExe = Resolve-UvExecutable
if (-not $uvExe) {
    Write-Host "[1/4] Installing uv..." -ForegroundColor Yellow
    Invoke-RestMethod -Uri "https://astral.sh/uv/install.ps1" | Invoke-Expression
    Add-ToSessionPath (Join-Path $env:USERPROFILE ".local\bin")
    Add-ToSessionPath (Join-Path $env:USERPROFILE ".cargo\bin")
    $uvExe = Resolve-UvExecutable
    if (-not $uvExe) {
        throw "uv installation completed, but uv.exe was not found. Restart PowerShell and re-run this script."
    }
} else {
    Write-Host "[1/4] Found uv: $uvExe"
}

$existingCli = Resolve-CliExecutable
$previousVersion = $null
if ($existingCli) {
    try {
        $previousVersion = (& $existingCli --version 2>$null | Out-String).Trim()
    } catch {
        $previousVersion = $null
    }
}
if ($previousVersion) {
    Write-Host "      Current installation: $previousVersion"
}

$tempDir = $null
try {
    if (-not [string]::IsNullOrWhiteSpace($WheelPath)) {
        $resolvedWheel = (Resolve-Path -LiteralPath $WheelPath).Path
        if (-not (Test-Path -LiteralPath $resolvedWheel -PathType Leaf)) {
            throw "Wheel file not found: $WheelPath"
        }
        if ([IO.Path]::GetExtension($resolvedWheel).ToLowerInvariant() -ne ".whl") {
            throw "Expected a .whl file, got: $resolvedWheel"
        }
        Write-Host "[2/4] Using local wheel: $resolvedWheel"
    } else {
        $baseDownloadUrl = if ($Tag -eq "latest") {
            "https://github.com/$Repo/releases/latest/download"
        } else {
            "https://github.com/$Repo/releases/download/$Tag"
        }
        $checksumUrl = "$baseDownloadUrl/SHA256SUMS.txt"
        Write-Host "[2/4] Resolving release wheel ($Tag) from $Repo..."
        $headers = @{
            "User-Agent" = "aseprite-mcp-installer"
        }
        $tempDir = Join-Path $env:TEMP ("aseprite-mcp-install-" + [Guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $tempDir -Force | Out-Null
        $checksumFile = Join-Path $tempDir "SHA256SUMS.txt"
        try {
            Invoke-WebRequest -Uri $checksumUrl -OutFile $checksumFile -Headers $headers -UseBasicParsing -TimeoutSec 30
        } catch {
            throw "Failed to fetch SHA256SUMS.txt from $checksumUrl. If GitHub is unreachable, download the .whl manually from https://github.com/$Repo/releases and run with -WheelPath <path-to-whl>. Error: $($_.Exception.Message)"
        }

        $wheelName = $null
        $expectedSha256 = $null
        foreach ($line in (Get-Content -LiteralPath $checksumFile -Encoding UTF8)) {
            if ($line -match '^\s*([0-9a-fA-F]{64})\s+\*?(aseprite_mcp-[^\s]+\.whl)\s*$') {
                $expectedSha256 = $Matches[1].ToLowerInvariant()
                $wheelName = $Matches[2]
                break
            }
        }
        if (-not $wheelName) {
            throw "SHA256SUMS.txt from $checksumUrl does not list an aseprite_mcp-*.whl asset."
        }

        $wheelDownloadBase = $baseDownloadUrl
        if ($Tag -eq "latest" -and $wheelName -match '^aseprite_mcp-([^-]+)-') {
            $wheelDownloadBase = "https://github.com/$Repo/releases/download/v$($Matches[1])"
        }
        $wheelUrl = "$wheelDownloadBase/$wheelName"
        $resolvedWheel = Join-Path $tempDir $wheelName
        Write-Host "      Downloading $wheelName..."
        try {
            Invoke-WebRequest -Uri $wheelUrl -OutFile $resolvedWheel -Headers $headers -UseBasicParsing -TimeoutSec 120
        } catch {
            throw "Failed to download $wheelName from $wheelUrl. Download it manually from https://github.com/$Repo/releases and run with -WheelPath <path-to-whl>. Error: $($_.Exception.Message)"
        }

        $actualSha256 = (Get-FileHash -LiteralPath $resolvedWheel -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actualSha256 -ne $expectedSha256) {
            throw "SHA-256 mismatch for $wheelName (expected $expectedSha256, got $actualSha256)."
        }
    }

    Write-Host "[3/4] Installing aseprite-mcp via uv tool..."
    & $uvExe tool install --python $PythonVersion --force --reinstall $resolvedWheel
    if ($LASTEXITCODE -ne 0) {
        throw "uv tool install failed with exit code $LASTEXITCODE."
    }

    & $uvExe tool update-shell
    Add-ToSessionPath (Join-Path $env:USERPROFILE ".local\bin")

    $cliExe = Resolve-CliExecutable
    if (-not $cliExe) {
        throw "Installation succeeded, but aseprite-mcp.exe was not found in PATH or %USERPROFILE%\.local\bin."
    }
    $installedVersion = (& $cliExe --version | Out-String).Trim()
    Write-Host "      Installed: $installedVersion ($cliExe)" -ForegroundColor Green

    if (-not $SkipCheck) {
        Write-Host "[4/4] Running environment check..."
        & $cliExe check
        if ($LASTEXITCODE -ne 0) {
            Write-Host ""
            Write-Host "NOTE: Installation succeeded, but environment check reported an issue above." -ForegroundColor Yellow
            Write-Host "      If Aseprite is installed in a custom folder, set ASEPRITE_PATH in your MCP client config env." -ForegroundColor Yellow
        }
    } else {
        Write-Host "[4/4] Skipped environment check (-SkipCheck)."
    }

    $cliForwardSlash = $cliExe.Replace("\", "/")
    Write-Host ""
    Write-Host "Done! Add this to your MCP client config:" -ForegroundColor Cyan
    Write-Host @'
{
  "mcpServers": {
    "aseprite": {
      "command": "aseprite-mcp"
    }
  }
}
'@
    Write-Host "If Aseprite is in a custom location (not Steam / Program Files / Scoop / PATH), add an env block:"
    Write-Host @'
{
  "mcpServers": {
    "aseprite": {
      "command": "aseprite-mcp",
      "env": {
        "ASEPRITE_PATH": "C:/Program Files/Aseprite/Aseprite.exe"
      }
    }
  }
}
'@
    $skillUrl = if ($Tag -eq "latest") {
        "https://github.com/$Repo/releases/latest/download/aseprite-mcp-use-skill.zip"
    } else {
        "https://github.com/$Repo/releases/download/$Tag/aseprite-mcp-use-skill.zip"
    }
    Write-Host "Tip: Restart already-open MCP clients after the first install so PATH updates take effect."
    Write-Host "     Fallback absolute command path: $cliForwardSlash"
    Write-Host "     Optional standalone skill package: $skillUrl"
} finally {
    if ($tempDir -and (Test-Path -LiteralPath $tempDir)) {
        Remove-Item -LiteralPath $tempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# One-time setup on Windows: makes a private Python environment (.venv) inside this folder and installs the three
# small packages the miner needs. Safe to run again; it only adds what is missing.
#
# Why a private environment: the miner's packages never touch any other Python program on the PC, and deleting
# this folder removes everything.
#
# Run it from this folder:   powershell -ExecutionPolicy Bypass -File setup.ps1
# Claude Code adds -NoPause: the window waits for a key press at the end only when a person started it by
# right-click, "Run with PowerShell" (that window closes by itself, and its messages would be lost).
param([switch]$NoPause)

$ErrorActionPreference = 'Stop'
Set-Location -Path $PSScriptRoot

function Finish([int]$code) {
    if (-not $NoPause) {
        Write-Host ''
        Read-Host 'Press Enter to close this window'
    }
    exit $code
}

# Anything unforeseen: say it in one line and keep the window open. Without this, a window opened by right-click
# closes at once and the person never sees why.
trap {
    Write-Host "Setup stopped: $($_.Exception.Message)"
    Finish 1
}

# What a program prints, or nothing when it fails or is missing. Its own function because with 'Stop' (above),
# Windows PowerShell turns any error text of a program into a crash: a .venv whose Python was uninstalled answers
# "No Python at ...", and setup died there instead of rebuilding it.
function Ask([string]$exe, [string[]]$arguments) {
    $ErrorActionPreference = 'SilentlyContinue'
    try {
        $out = & $exe @arguments 2>$null
        if ($LASTEXITCODE -eq 0) { return $out }
    } catch { }
}

# A folder that OneDrive (or another sync tool) keeps in step can lock the miner's files while they sync, and a
# locked file stops a run. The miner works there, but a plain folder such as C:\LeadsMiner is safer.
if ($env:OneDrive -and $PSScriptRoot.StartsWith($env:OneDrive, [System.StringComparison]::OrdinalIgnoreCase)) {
    Write-Host 'Note: this folder is inside OneDrive. Syncing can lock files during a run. A folder outside OneDrive, such as C:\LeadsMiner, is safer.'
}

# Python 3.11 or newer: older versions get no security fixes any more (3.10 ended in October 2026), and the fixed
# versions of the packages in requirements.txt need 3.11 (pip-audit lists the advisories).
# Each candidate is the program plus its first arguments ("py -3.13" is the Windows Python launcher; "py -3" is the
# newest Python 3 it knows).
$minor = 11
$candidates = @(@('py', '-3.14'), @('py', '-3.13'), @('py', '-3.12'), @('py', '-3.11'), @('py', '-3'), @('python'))
$found = $null
foreach ($c in $candidates) {
    $v = Ask $c[0] (@($c | Select-Object -Skip 1) + @('-c', "import sys; print('%d.%d' % sys.version_info[:2])"))
    if ($v) {
        $parts = $v.Trim().Split('.')
        if ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge $minor) { $found = $c; break }
    }
}

# An environment made earlier with an older Python, or with one that has been removed since, or left half made by a
# setup that was interrupted, cannot take the packages: it is rebuilt (it only holds the packages, never keys,
# settings or leads).
if (Test-Path '.venv\Scripts\python.exe') {
    $v = Ask '.venv\Scripts\python.exe' @('-c', 'import sys, pip; print(sys.version_info[1])')
    if (-not $v -or [int]$v -lt $minor) {
        if (-not $found) {
            Write-Host 'This folder''s Python environment is too old or broken, and Python 3.11 or newer is needed. Install it from https://www.python.org/downloads/ (tick "Add python.exe to PATH"), then run this again.'
            Finish 1
        }
        Write-Host 'Rebuilding the private Python environment...'
        Remove-Item -Recurse -Force '.venv'
    }
}

if (-not (Test-Path '.venv\Scripts\python.exe')) {
    if (-not $found) {
        Write-Host 'Python 3.11 or newer is needed. Install it from https://www.python.org/downloads/ (tick "Add python.exe to PATH"), then run this again.'
        Finish 1
    }
    Write-Host 'Making the private Python environment (.venv)...'
    $exe = $found[0]
    $pre = @($found | Select-Object -Skip 1)
    & $exe @pre -m venv .venv
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'The private Python environment could not be made (see above). Close anything using this folder, delete the .venv folder in it if there is one, and run this again.'
        Finish 1
    }
}

Write-Host 'Installing packages...'
# pip itself gets security fixes too, and the copy that comes with Python can be old.
& .venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check --upgrade pip
if ($LASTEXITCODE -ne 0) { Write-Host 'Note: pip could not update itself (see above). Going on with the pip that came with Python.' }
& .venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check -r requirements.txt
if ($LASTEXITCODE -ne 0) { Write-Host 'Package install failed (see above). Check the internet connection and run this again.'; Finish 1 }

# The pre-commit hook scans for keys before every commit (only matters if you change the code and use git).
if (Test-Path '.git') { git config core.hooksPath .githooks | Out-Null }

& .venv\Scripts\python.exe -m miner selftest --setup
if ($LASTEXITCODE -ne 0) { Write-Host 'The self-test found a problem (see above).'; Finish 1 }
Write-Host ''
Write-Host 'Setup done. Next: open this folder in Claude Code and say "start onboarding".'
Write-Host 'Your own page: double-click "Open Leads Miner" in this folder. It shows the next step now, and your leads later.'
Finish 0

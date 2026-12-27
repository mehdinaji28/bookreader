# Installs what is missing, starts Ollama, the backend and the frontend in the background
# and opens the browser.
# run.bat calls this without a window; stop.bat calls it with -Stop.
param([switch]$Stop)
$ErrorActionPreference = 'Stop'

$title = 'Local Translate'
$backendDir = Join-Path $PSScriptRoot 'backend'
$frontendDir = Join-Path $PSScriptRoot 'frontend'
$vite = Join-Path $frontendDir 'node_modules\vite\bin\vite.js'
$app = 'http://localhost:5173'

function Show-Message($text, $icon, $seconds = 0) {
    # 0x1C0000: right to left, above the other windows. With seconds the message closes by itself.
    $null = (New-Object -ComObject WScript.Shell).Popup($text, $seconds, $title, $icon + 0x1C0000)
}

function Confirm-Download {
    # 36: a question with Yes and No; 6 is Yes.
    $text = "هنوز هیچ مدلی برای ترجمه نصب نیست.`n`nمدل gemma4 دانلود شود؟ حجم آن حدود ۹٫۶ گیگابایت است."
    (New-Object -ComObject WScript.Shell).Popup($text, 0, $title, 36 + 0x1C0000) -eq 6
}

function Test-Port($port) {
    [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $port
}

function Get-Page($url) {
    # Windows needs about two seconds to refuse a closed port, so look first.
    if (-not (Test-Port ([uri]$url).Port)) { return '' }
    try {
        $request = [Net.WebRequest]::Create($url)
        $request.Proxy = $null
        $request.Timeout = 2000
        $response = $request.GetResponse()
        try { (New-Object IO.StreamReader $response.GetResponseStream()).ReadToEnd() } finally { $response.Close() }
    } catch { '' }
}

# Asked through the frontend, this also proves that it is our page on that port.
function Test-Backend { (Get-Page 'http://127.0.0.1:8000/api/health') -like '*"ok"*' }
function Test-Frontend { (Get-Page "$app/api/health") -like '*"ok"*' }
function Test-Ollama { (Get-Page 'http://127.0.0.1:11434') -ne '' }

# Whether every package of requirements.txt is installed in the version it names.
function Test-Packages {
    python -c "import re, sys, importlib.metadata as m
for line in open(sys.argv[1]):
    if '==' in line and m.version(re.split(r'[\[=]', line)[0]) != line.strip().split('==')[1]: sys.exit(1)" "$backendDir\requirements.txt"
    $LASTEXITCODE -eq 0
}

# The same for the frontend. npm leaves out optional packages of other systems.
function Test-Modules {
    $installed = Join-Path $frontendDir 'node_modules\.package-lock.json'
    if (-not (Test-Path -LiteralPath $vite) -or -not (Test-Path -LiteralPath $installed)) { return $false }
    node -e "const read = f => JSON.parse(require('fs').readFileSync(f)).packages
const want = read(process.argv[1]), have = read(process.argv[2])
process.exit(Object.keys(want).every(k => !k || (have[k] ? have[k].version === want[k].version : want[k].optional)) ? 0 : 1)" "$frontendDir\package-lock.json" $installed
    $LASTEXITCODE -eq 0
}

# Runs in a window of its own, because a download can take minutes.
function Install-Part($name, $command) {
    $show = "title $title - setup & echo Installing $name. This window closes by itself. & echo. & $command"
    $window = Start-Process cmd "/s /c `"$show`"" -WorkingDirectory $PSScriptRoot -PassThru -Wait
    if ($window.ExitCode -ne 0) {
        throw "نصب $name کامل نشد. اینترنت را بررسی کنید و دوباره run.bat را بزنید.`n`nاگر باز هم نشد، این دستور را در پوشهٔ برنامه اجرا کنید تا علت را ببینید:`n$command"
    }
}

# Only what this file started: a server started by hand has another command line.
function Get-Mine {
    Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='node.exe'" | Where-Object {
        $_.CommandLine -match [regex]::Escape("--app-dir `"$backendDir`"") -or $_.CommandLine -match [regex]::Escape("`"$vite`"")
    }
}

function Stop-Mine {
    $mine = @(Get-Mine)
    foreach ($p in $mine) { cmd /c "taskkill /PID $($p.ProcessId) /T /F >nul 2>&1" }
    $mine.Count -gt 0
}

function Start-Server($name, $port, $file, $arguments, $folder, $test) {
    if (& $test) { return }
    if (Test-Port $port) {
        throw "برنامهٔ دیگری از پورت $port استفاده می‌کند. آن را ببندید و دوباره امتحان کنید."
    }
    $log = Join-Path $env:TEMP "local-translate-$name.log"
    $output = Join-Path $env:TEMP "local-translate-$name-output.log"
    $script:started = $true
    $server = Start-Process $file $arguments -WorkingDirectory $folder -WindowStyle Hidden -PassThru `
        -RedirectStandardError $log -RedirectStandardOutput $output
    $limit = (Get-Date).AddSeconds(60)
    while (-not (& $test)) {
        if ($server.HasExited -or (Get-Date) -gt $limit) {
            $end = (@(Get-Content -LiteralPath $output, $log -Encoding UTF8) | Where-Object { $_.Trim() } |
                Select-Object -Last 4) -join "`n"
            throw "بخش $name بالا نیامد.`n`n$end`n`n$log"
        }
        Start-Sleep -Milliseconds 300
    }
}

if ($Stop) {
    if (Stop-Mine) { Show-Message 'برنامه بسته شد. Ollama کنار ساعت ویندوز باز می‌ماند.' 64 4 }
    else { Show-Message 'برنامه‌ای که با run.bat اجرا شده باشد پیدا نشد.' 64 4 }
    exit 0
}

# A second click while the first one is still starting does nothing.
$one = New-Object Threading.Mutex($false, 'LocalTranslateLauncher')
try { $free = $one.WaitOne(0) } catch [Threading.AbandonedMutexException] { $free = $true }
if (-not $free) { exit 0 }

$started = $false
try {
    foreach ($need in @('python', 'Python 3.12', 'python.org/downloads'), @('node', 'Node.js 22', 'nodejs.org'), @('ollama', 'Ollama', 'ollama.com')) {
        if (-not (Get-Command $need[0] -ErrorAction SilentlyContinue)) {
            throw "$($need[1]) روی این کامپیوتر پیدا نشد. آن را از $($need[2]) نصب کنید و دوباره run.bat را بزنید."
        }
    }
    # Without Python, Windows has a python command that only opens its store and prints no version.
    $python = (python -c "import sys; print('%d.%d' % sys.version_info[:2])") -as [version]
    if ($python -lt [version]'3.10' -or $python -ge [version]'3.13') {
        # The SQLAlchemy version in requirements.txt does not start on 3.13.
        throw "برنامه به Python 3.10 تا 3.12 نیاز دارد. نسخهٔ 3.12 را از python.org/downloads نصب کنید و گزینهٔ Add to PATH را بزنید."
    }
    $node = [version]((node --version) -replace '^v')
    if ($node -lt [version]'20.19' -or ($node -ge [version]'21.0' -and $node -lt [version]'22.12')) {
        throw "Node.js $node قدیمی است. نسخهٔ 22 یا تازه‌تر را از nodejs.org نصب کنید."
    }
    if (-not (Test-Backend) -and -not (Test-Packages)) {
        Install-Part 'backend' 'python -m pip install --disable-pip-version-check -r backend\requirements.txt'
    }
    if (-not (Test-Frontend) -and -not (Test-Modules)) {
        Install-Part 'frontend' 'npm --prefix frontend install --no-audit --no-fund'
    }
    if (-not (Test-Ollama)) {
        # Any ollama command starts the Ollama app when it is not running.
        Start-Process ollama 'list' -WindowStyle Hidden
        $limit = (Get-Date).AddSeconds(30)
        while (-not (Test-Ollama)) {
            if ((Get-Date) -gt $limit) { throw 'Ollama بالا نیامد. آن را از منوی Start باز کنید و دوباره امتحان کنید.' }
            Start-Sleep -Milliseconds 300
        }
    }
    $models = Get-Page 'http://127.0.0.1:11434/api/tags'
    if ($models -and -not (ConvertFrom-Json $models).models -and (Confirm-Download)) {
        Install-Part 'gemma4' 'ollama pull gemma4'
    }
    $env:PYTHONIOENCODING = 'utf-8'
    Start-Server 'backend' 8000 'python' "-m uvicorn main:app --port 8000 --app-dir `"$backendDir`"" $backendDir ${function:Test-Backend}
    Start-Server 'frontend' 5173 'node' "`"$vite`"" $frontendDir ${function:Test-Frontend}
    Start-Process $app
} catch {
    # Nothing may keep running unseen after a failed start.
    if ($started) { $null = Stop-Mine }
    Show-Message $_.Exception.Message 16
    exit 1
} finally {
    $one.ReleaseMutex()
}

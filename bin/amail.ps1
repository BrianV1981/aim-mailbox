$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$SrcPath = Join-Path $RepoRoot "src"
$PrevPythonPath = $env:PYTHONPATH
$PrevPythonUtf8 = $env:PYTHONUTF8
$PrevPythonIoEnc = $env:PYTHONIOENCODING
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
try {
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [Console]::InputEncoding = $utf8
    [Console]::OutputEncoding = $utf8
    $OutputEncoding = $utf8
} catch {
}

try {
    if ($env:PYTHONPATH) {
        $parts = $env:PYTHONPATH -split ";"
        if ($parts -notcontains $SrcPath) {
            $env:PYTHONPATH = "$SrcPath;$env:PYTHONPATH"
        }
    } else {
        $env:PYTHONPATH = $SrcPath
    }

    $Entrypoint = Join-Path $RepoRoot "src\aim_mailbox\__main__.py"
    $PyLauncher = Get-Command py -ErrorAction SilentlyContinue
    $PyCmd = Get-Command python -ErrorAction SilentlyContinue | Where-Object {
        $_.Source -notlike "*\Microsoft\WindowsApps\python.exe"
    } | Select-Object -First 1

    if ($PyCmd) {
        if ($MyInvocation.ExpectingInput) {
            $input | & $PyCmd.Source -X utf8 -S $Entrypoint @args
        } else {
            & $PyCmd.Source -X utf8 -S $Entrypoint @args
        }
        exit $LASTEXITCODE
    } elseif ($PyLauncher) {
        if ($MyInvocation.ExpectingInput) {
            $input | & $PyLauncher.Source -3 -X utf8 -S $Entrypoint @args
        } else {
            & $PyLauncher.Source -3 -X utf8 -S $Entrypoint @args
        }
        exit $LASTEXITCODE
    } else {
        [Console]::Error.WriteLine("[ERROR] Python 3.10+ is required on PATH.")
        exit 1
    }
} finally {
    $env:PYTHONPATH = $PrevPythonPath
    $env:PYTHONUTF8 = $PrevPythonUtf8
    $env:PYTHONIOENCODING = $PrevPythonIoEnc
}

$ErrorActionPreference = "Stop"
$Target = Join-Path $PSScriptRoot "amail.ps1"
if ($MyInvocation.ExpectingInput) {
    $input | & $Target @args
} else {
    & $Target @args
}
exit $LASTEXITCODE

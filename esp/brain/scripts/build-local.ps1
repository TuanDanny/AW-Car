param(
    [string] $Ninja = 'ninja'
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$config = Join-Path $project 'sdkconfig'
$tokenLine = Select-String -LiteralPath $config -Pattern '^CONFIG_GEMINI_DEVICE_TOKEN="(.*)"$' |
    Select-Object -First 1
$deviceToken = if ($tokenLine) { $tokenLine.Matches[0].Groups[1].Value } else { '' }

& $Ninja -C (Join-Path $project 'build') 2>&1 | ForEach-Object {
    $line = [string]$_
    if ($deviceToken) { $line = $line.Replace($deviceToken, '[REDACTED]') }
    if ($line -notmatch '(?i)GEMINI_DEVICE_TOKEN|BRAIN_DEVICE_TOKEN|Bearer |API_KEY') {
        $line
    }
}
exit $LASTEXITCODE

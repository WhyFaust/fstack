$launcher = Join-Path $PSScriptRoot '../../../launchers/fstack.ps1'
& $launcher compare-collection @args
exit $LASTEXITCODE

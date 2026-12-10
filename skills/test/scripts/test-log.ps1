$launcher = Join-Path $PSScriptRoot '../../../launchers/fstack.ps1'
& $launcher test-log @args
exit $LASTEXITCODE

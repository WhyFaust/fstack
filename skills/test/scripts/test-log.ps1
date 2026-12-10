$ErrorActionPreference = 'Stop'
$package = [IO.Directory]::GetParent($PSScriptRoot).Parent.Parent.FullName
$launcher = [IO.Path]::Combine($package, 'launchers', 'fstack.ps1')
& $launcher test-log @args
exit $LASTEXITCODE

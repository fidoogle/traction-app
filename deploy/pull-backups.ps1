# Copy the server's database backups to this Windows PC (see docs/BACKUPS.md).
param(
    [Parameter(Mandatory)] [string] $Server,     # e.g. root@203.0.113.10
    [Parameter(Mandatory)] [string] $KeyFile,    # SSH private key for that account
    [string] $Destination = "$env:USERPROFILE\TractionBackups",
    [string] $RemoteDir = "/opt/traction-app/backups",
    [int] $KeepDays = 60,
    [switch] $Notify                             # pop up a message on failure
)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $Destination | Out-Null
$log = Join-Path $Destination "pull-backups.log"
$ssh = @("-i", $KeyFile, "-o", "BatchMode=yes", "-o", "ConnectTimeout=20")

try {
    $remote = @(& ssh @ssh $Server "ls -1 $RemoteDir | grep '^traction-.*\.dump$'")
    if ($LASTEXITCODE -ne 0 -or $remote.Count -eq 0) { throw "Could not list any backups on the server." }

    $copied = 0
    foreach ($name in $remote) {
        $target = Join-Path $Destination $name
        if (Test-Path $target) { continue }
        & scp @ssh -q "${Server}:$RemoteDir/$name" "$target.partial"
        if ($LASTEXITCODE -ne 0) { throw "Copying $name failed." }
        $expected = ((& ssh @ssh $Server "sha256sum $RemoteDir/$name") -split " ")[0]
        if ((Get-FileHash "$target.partial" -Algorithm SHA256).Hash -ne $expected) { throw "$name arrived damaged." }
        Move-Item "$target.partial" $target
        $copied++
    }

    # The newest name carries the date it was made; complain if the server has stopped making them.
    $newest = @($remote | Sort-Object)[-1]
    $made = [datetime]::ParseExact($newest.Substring(9, 8), "yyyyMMdd", $null)
    if ($made -lt (Get-Date).Date.AddDays(-2)) { throw "The server's newest backup is old: $newest" }

    Get-ChildItem $Destination -Filter "traction-*.dump" |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) } |
        Remove-Item
    Add-Content $log "$(Get-Date -Format s) OK, copied $copied, newest $newest"
}
catch {
    Add-Content $log "$(Get-Date -Format s) FAILED: $_"
    if ($Notify) { & msg.exe $env:USERNAME "Traction backup copy failed: $_" }
    exit 1
}

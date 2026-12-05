# Run ONCE on each staff PC, as Administrator, with root.crt (from the server's C:\HMS\caddy\root.crt) next to this file:
#   powershell -ExecutionPolicy Bypass -File staff_pc_setup.ps1 -ServerIP 192.168.0.150
# Adds "hms.cmc.local" pointing to the server, and trusts the server's HTTPS certificate. Then open https://hms.cmc.local
param([Parameter(Mandatory = $true)][string]$ServerIP)
$ErrorActionPreference = "Stop"
if ($ServerIP -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { throw "ServerIP must look like 192.168.0.150" }
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$hosts = "C:\Windows\System32\drivers\etc\hosts"
$lines = Get-Content $hosts | Where-Object { $_ -notmatch "\shms\.cmc\.local(\s|$)" }
$lines + "$ServerIP`thms.cmc.local`t# HMS server" | Set-Content $hosts -Encoding ASCII
Import-Certificate -FilePath (Join-Path $here "root.crt") -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
Write-Host "Done. Open https://hms.cmc.local"

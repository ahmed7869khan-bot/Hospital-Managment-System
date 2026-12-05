# Trust the HMS server's own HTTPS certificate on THIS PC (run as Administrator, with the caddy service running).
$dst = "C:\HMS\caddy"
Start-Transcript -Path "$dst\trust.log" -Force | Out-Null
& "$dst\caddy.exe" trust --address localhost:2019
$root = "$dst\data\pki\authorities\local\root.crt"
if (Test-Path $root) { Copy-Item $root "$dst\root.crt" -Force; Write-Host "root certificate for staff PCs: $dst\root.crt" }
Stop-Transcript | Out-Null

# One-time HTTPS setup on the HMS server. Run as Administrator:
#   powershell -ExecutionPolicy Bypass -File deploy\setup_https_admin.ps1
# 1. copies Caddy to C:\HMS\caddy   2. hosts entry hms.cmc.local -> this PC   3. firewall: allow HTTPS (443) on private networks
# 4. installs Caddy as an automatic Windows service   5. trusts Caddy's own root certificate on this PC
# Everything is written to C:\HMS\caddy\setup.log.
$ErrorActionPreference = "Stop"
$src = Split-Path -Parent $MyInvocation.MyCommand.Path
$dst = "C:\HMS\caddy"
New-Item -ItemType Directory -Force "$dst\data", "$dst\logs" | Out-Null
Start-Transcript -Path "$dst\setup.log" -Force | Out-Null
try {
    Write-Host "1. Copying Caddy"
    if (Get-Service caddy -ErrorAction SilentlyContinue) { Stop-Service caddy -Force -ErrorAction SilentlyContinue; Start-Sleep 2 }
    Copy-Item "$src\caddy\caddy.exe" "$dst\caddy.exe" -Force
    Copy-Item "$src\Caddyfile.server" "$dst\Caddyfile" -Force
    & "$dst\caddy.exe" validate --config "$dst\Caddyfile" --adapter caddyfile
    if ($LASTEXITCODE -ne 0) { throw "Caddyfile is not valid" }

    Write-Host "2. Hosts entry"
    $hosts = "C:\Windows\System32\drivers\etc\hosts"
    if (-not (Select-String -Path $hosts -Pattern "\shms\.cmc\.local(\s|$)" -Quiet)) {
        Add-Content -Path $hosts -Value "`r`n127.0.0.1`thms.cmc.local`t# HMS (this server)" -Encoding ASCII
    }

    Write-Host "3. Firewall"
    # netsh works even where the NetSecurity cmdlets fail ("No mapping between account names and security IDs")
    $existing = netsh advfirewall firewall show rule name="HMS HTTPS (Caddy)" 2>$null | Select-String "Rule Name"
    if (-not $existing) {
        netsh advfirewall firewall add rule name="HMS HTTPS (Caddy)" dir=in action=allow protocol=TCP localport=443 profile=private,domain | Out-Host
    }
    netsh advfirewall show currentprofile | Select-String "Profile Settings" | Out-Host

    Write-Host "4. Windows service"
    if (-not (Get-Service caddy -ErrorAction SilentlyContinue)) {
        $bin = "`"$dst\caddy.exe`" run --config `"$dst\Caddyfile`" --adapter caddyfile"
        sc.exe create caddy binPath= $bin start= auto DisplayName= "Caddy (HMS HTTPS)" | Out-Host
        sc.exe description caddy "HTTPS for the Hospital Management System (reverse proxy to 127.0.0.1:8000)" | Out-Host
        sc.exe failure caddy reset= 86400 actions= restart/5000/restart/5000/restart/30000 | Out-Host
    }
    Start-Service caddy
    $ok = $false
    for ($i = 0; $i -lt 30; $i++) {
        try { Invoke-WebRequest -Uri "http://localhost:2019/config/" -UseBasicParsing -TimeoutSec 2 | Out-Null; $ok = $true; break } catch { Start-Sleep 1 }
    }
    if (-not $ok) { throw "Caddy service did not start - see C:\HMS\caddy\logs" }
    Start-Sleep 3

    Write-Host "5. Trusting Caddy's root certificate"
    & "$dst\caddy.exe" trust --address localhost:2019
    $root = "$dst\data\pki\authorities\local\root.crt"
    if (Test-Path $root) { Copy-Item $root "$dst\root.crt" -Force; Write-Host "   root certificate for staff PCs: $dst\root.crt" }
    Write-Host "DONE"
} catch {
    Write-Host ("FAILED: " + $_.Exception.Message)
} finally {
    Stop-Transcript | Out-Null
}

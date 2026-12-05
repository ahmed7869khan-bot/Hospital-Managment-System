# Creates the Windows scheduled tasks for the Hospital Management System. Run ONCE as Administrator:
#   powershell -ExecutionPolicy Bypass -File deploy\schedule_tasks.ps1 [-StartNow]
#   HMS server         - starts the app when Windows starts (SYSTEM, no login needed, never time-limited, runs on battery)
#   HMS backup         - every day at 02:00
#   HMS reminders      - every day at 18:00 (reminders for tomorrow's appointments)
#   HMS restore drill  - 1st of every month at 03:00 (result on the Go-live checklist page)
# Uses schtasks.exe with task XML (works even where the ScheduledTasks PowerShell cmdlets fail). Logs: C:\HMS\logs
param([switch]$StartNow)
$ErrorActionPreference = "Stop"
$App = Split-Path -Parent $PSScriptRoot
$Logs = "C:\HMS\logs"
New-Item -ItemType Directory -Force $Logs | Out-Null
Start-Transcript -Path "$Logs\schedule_setup.log" -Force | Out-Null
try {
    # the real python.exe (not the Microsoft Store shortcut in WindowsApps, which SYSTEM cannot run)
    $Py = (& python -c "import sys; print(sys.executable)").Trim()
    if (-not (Test-Path $Py) -or $Py -match "WindowsApps") { throw "Could not find the real python.exe ($Py)" }
    Write-Host "App: $App"
    Write-Host "Python: $Py"
    $wrap = @{
        "run_server_task.cmd"    = "run_server.py >> `"$Logs\server.log`" 2>&1"
        "backup_task.cmd"        = "manage.py backup >> `"$Logs\backup.log`" 2>&1"
        "restore_drill_task.cmd" = "manage.py restore-drill >> `"$Logs\restore_drill.log`" 2>&1"
    }
    foreach ($name in $wrap.Keys) {
        "@echo off`r`ncd /d `"$App`"`r`nset DISABLE_SQLALCHEMY_CEXT=1`r`necho [%date% %time%] $name start >> `"$Logs\tasks.log`"`r`n`"$Py`" $($wrap[$name])`r`n" |
            Set-Content -Path (Join-Path $PSScriptRoot $name) -Encoding ASCII
    }
    function New-TaskXml($cmd, $trigger, $limit) {
        $esc = [Security.SecurityElement]::Escape($cmd)
        @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Hospital Management System</Description></RegistrationInfo>
  <Triggers>$trigger</Triggers>
  <Principals><Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <ExecutionTimeLimit>$limit</ExecutionTimeLimit>
    <Priority>5</Priority>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author"><Exec><Command>$esc</Command></Exec></Actions>
</Task>
"@
    }
    $start = (Get-Date).ToString("yyyy-MM-dd")
    $tasks = @(
        @("HMS server", "run_server_task.cmd", "<BootTrigger><Enabled>true</Enabled><Delay>PT30S</Delay></BootTrigger>", "PT0S"),
        @("HMS backup", "backup_task.cmd", "<CalendarTrigger><StartBoundary>${start}T02:00:00</StartBoundary><Enabled>true</Enabled><ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>", "PT2H"),
        @("HMS reminders", "reminders_task.cmd", "<CalendarTrigger><StartBoundary>${start}T18:00:00</StartBoundary><Enabled>true</Enabled><ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>", "PT1H"),
        @("HMS restore drill", "restore_drill_task.cmd", "<CalendarTrigger><StartBoundary>${start}T03:00:00</StartBoundary><Enabled>true</Enabled><ScheduleByMonth><DaysOfMonth><Day>1</Day></DaysOfMonth><Months><January/><February/><March/><April/><May/><June/><July/><August/><September/><October/><November/><December/></Months></ScheduleByMonth></CalendarTrigger>", "PT2H")
    )
    foreach ($t in $tasks) {
        $xmlPath = Join-Path $env:TEMP ("hms_task_" + ($t[0] -replace ' ', '_') + ".xml")
        New-TaskXml (Join-Path $PSScriptRoot $t[1]) $t[2] $t[3] | Set-Content -Path $xmlPath -Encoding Unicode
        schtasks /Create /F /TN $t[0] /XML $xmlPath | Out-Host
        Remove-Item $xmlPath -Force
    }
    if ($StartNow) {
        Write-Host "Starting HMS server now"
        schtasks /End /TN "HMS server" 2>$null | Out-Null
        Start-Sleep 2
        # the old app process can outlive its task: stop whatever still listens on 127.0.0.1:8000
        netstat -ano | Select-String "127.0.0.1:8000\s.*LISTENING" | ForEach-Object {
            $procId = ($_.ToString() -split "\s+")[-1]
            if ($procId -match "^\d+$") { taskkill /F /PID $procId | Out-Null }
        }
        Start-Sleep 1
        schtasks /Run /TN "HMS server" | Out-Host
    }
    Write-Host "DONE"
} catch {
    Write-Host ("FAILED: " + $_.Exception.Message)
} finally {
    Stop-Transcript | Out-Null
}

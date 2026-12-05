# Registers two Task Scheduler jobs for this repository.
# The owner runs this script. It does not run by itself.
# Paths come from this file's folder. There is no personal path in the script.
#
# Weekly: Saturday 9:00 AM local, desk.py momo --notify (dry run, no orders).
# Monthly: the first Saturday of the month, 10:00 AM local, desk.py review.
#
# By default the tasks run only when the user is logged on, so Windows does
# not ask for a password. Pass -RunWhetherLoggedOn to request the other
# setting. Windows then asks for the account password and stores it in the
# task. This script never writes that password into the repository.
#
# Missed runs start after a restart or shutdown (StartWhenAvailable). A
# failed start is retried 3 times, 10 minutes apart. The tasks may run on
# battery. Running this script again replaces both tasks (-Force).

param(
    [switch]$RunWhetherLoggedOn
)

$ErrorActionPreference = "Stop"
$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Python = Join-Path $Repo ".venv\Scripts\python.exe"
$Desk = Join-Path $Repo "desk.py"

if (-not (Test-Path $Python)) {
    throw "Python was not found at $Python. Create the virtual environment in the repository first."
}
if (-not (Test-Path $Desk)) {
    throw "desk.py was not found in $Repo."
}

function New-LoggedOnPrincipal {
    if ($RunWhetherLoggedOn) {
        Write-Host "Windows will ask for the account password so the task can run when you are logged off."
        return New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Password -RunLevel Limited
    }
    return New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
}

$Principal = New-LoggedOnPrincipal
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 10)

$NotifyAction = New-ScheduledTaskAction -Execute $Python -Argument "`"$Desk`" momo --notify" -WorkingDirectory $Repo
$NotifyTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Saturday -At 9:00am
Register-ScheduledTask -TaskName "PaperDeskMomoWeeklyNote" -Action $NotifyAction -Trigger $NotifyTrigger `
    -Principal $Principal -Settings $Settings -Force | Out-Null
Write-Host "Registered PaperDeskMomoWeeklyNote for Saturday 9:00 AM."

$Logon = "InteractiveToken"
if ($RunWhetherLoggedOn) {
    $Logon = "Password"
}
$PyXml = [System.Security.SecurityElement]::Escape($Python)
$ArgXml = [System.Security.SecurityElement]::Escape("`"$Desk`" review")
$DirXml = [System.Security.SecurityElement]::Escape($Repo)
$ReviewXml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Principals>
    <Principal id="Author">
      <LogonType>$Logon</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RestartOnFailure>
      <Interval>PT10M</Interval>
      <Count>3</Count>
    </RestartOnFailure>
    <Enabled>true</Enabled>
  </Settings>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-03T10:00:00</StartBoundary>
      <ScheduleByMonthDayOfWeek>
        <Weeks><Week>1</Week></Weeks>
        <DaysOfWeek><Saturday /></DaysOfWeek>
        <Months>
          <January /><February /><March /><April /><May /><June />
          <July /><August /><September /><October /><November /><December />
        </Months>
      </ScheduleByMonthDayOfWeek>
    </CalendarTrigger>
  </Triggers>
  <Actions Context="Author">
    <Exec>
      <Command>$PyXml</Command>
      <Arguments>$ArgXml</Arguments>
      <WorkingDirectory>$DirXml</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@
Register-ScheduledTask -TaskName "PaperDeskMonthlyReview" -Xml $ReviewXml -Force | Out-Null
Write-Host "Registered PaperDeskMonthlyReview for the first Saturday at 10:00 AM."
Write-Host "Working directory: $Repo"
if ($RunWhetherLoggedOn) {
    Write-Host "Logon setting: run whether or not the user is logged on."
} else {
    Write-Host "Logon setting: only when the user is logged on. Pass -RunWhetherLoggedOn to change that."
}

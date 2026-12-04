# Removes the two Task Scheduler jobs this repository registers.
# Paths are not required. The task names are fixed. Nothing else is deleted.

$ErrorActionPreference = "Stop"
foreach ($Name in @("PaperDeskMomoWeeklyNote", "PaperDeskMonthlyReview")) {
    $existing = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if ($null -eq $existing) {
        Write-Host "$Name is not registered."
        continue
    }
    Unregister-ScheduledTask -TaskName $Name -Confirm:$false
    Write-Host "Removed $Name."
}

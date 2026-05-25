param(
    [string]$TaskName = "IncubeIn WhatsApp Bot"
)

$workingDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$runnerPath = Join-Path $workingDirectory "run_bot.cmd"

if (-not (Test-Path $runnerPath)) {
    throw "Could not find run_bot.cmd in $workingDirectory"
}

$action = New-ScheduledTaskAction `
    -Execute "cmd.exe" `
    -Argument "/c `"$runnerPath`"" `
    -WorkingDirectory $workingDirectory

$trigger = New-ScheduledTaskTrigger -Daily -At "12:00AM"
$trigger.RepetitionInterval = (New-TimeSpan -Hours 4)
$trigger.RepetitionDuration = (New-TimeSpan -Days 1)

$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Description "Runs the IncubeIn WhatsApp scrapers every 4 hours (6 times per day)." `
    -Force

Write-Host "Scheduled task '$TaskName' registered successfully."
Write-Host "It will run every 4 hours from 12:00 AM, for 6 runs each day."

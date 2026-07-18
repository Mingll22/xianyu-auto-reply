[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateRange(1, 65535)]
    [int]$Port
)

$ErrorActionPreference = 'Stop'
$WslCreatorId = '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}'
$RuleName = "XianyuAutoReply-Frontend-LAN-$Port"
$DisplayName = "Xianyu Auto Reply Frontend LAN ($Port)"

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-Administrator)) {
    Write-Host "Requesting administrator access to allow WSL frontend TCP $Port from LocalSubnet only..."
    $arguments = @(
        '-NoLogo',
        '-NoProfile',
        '-ExecutionPolicy', 'Bypass',
        '-File', ('"{0}"' -f $PSCommandPath),
        '-Port', $Port
    )
    $process = Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList $arguments -Wait -PassThru
    exit $process.ExitCode
}

$rule = Get-NetFirewallHyperVRule -Name $RuleName -ErrorAction SilentlyContinue
if ($null -eq $rule) {
    New-NetFirewallHyperVRule `
        -Name $RuleName `
        -DisplayName $DisplayName `
        -Direction Inbound `
        -VMCreatorId $WslCreatorId `
        -Protocol TCP `
        -LocalPorts $Port `
        -RemoteAddresses LocalSubnet `
        -Action Allow `
        -Enabled True `
        -Profiles Any | Out-Null
    Write-Host "Created WSL Hyper-V firewall rule: $DisplayName"
} else {
    Set-NetFirewallHyperVRule `
        -Name $RuleName `
        -NewDisplayName $DisplayName `
        -Direction Inbound `
        -VMCreatorId $WslCreatorId `
        -Protocol TCP `
        -LocalPorts $Port `
        -RemoteAddresses LocalSubnet `
        -Action Allow `
        -Enabled True `
        -Profiles Any | Out-Null
    Write-Host "Updated WSL Hyper-V firewall rule: $DisplayName"
}

$verifiedRule = Get-NetFirewallHyperVRule -Name $RuleName -ErrorAction Stop
if (
    $verifiedRule.Enabled -ne $true -or
    $verifiedRule.Direction -ne 'Inbound' -or
    $verifiedRule.Action -ne 'Allow' -or
    $verifiedRule.Protocol -ne 'TCP' -or
    @($verifiedRule.LocalPorts) -notcontains "$Port" -or
    @($verifiedRule.RemoteAddresses) -notcontains 'LocalSubnet'
) {
    throw "Firewall rule verification failed: $RuleName"
}

Write-Host "LAN clients can now access the frontend through this host's LAN IP on TCP $Port."

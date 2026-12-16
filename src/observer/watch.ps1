param([int]$ReaderParent)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
while (Get-Process -Id $ReaderParent -ErrorAction SilentlyContinue) {
    if (Test-Path -LiteralPath $env:GAL_PAUSE) { Start-Sleep -Seconds 2; continue }
    if ($env:GAL_EXE) {
        $name = [System.Management.Automation.WildcardPattern]::Escape([IO.Path]::GetFileNameWithoutExtension($env:GAL_EXE))
        $target = Get-Process -Name $name -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 -and $_.Path -eq $env:GAL_EXE } | Select-Object -First 1
    } else {
        $target = Get-Process -Name SenrenBanka -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    }
    if ($target) {
        [Console]::WriteLine('START')
        try {
            & ([scriptblock]::Create([IO.File]::ReadAllText((Join-Path (Split-Path $env:GAL_WATCH) 'window.ps1')))) $target.Id '' 86400 $ReaderParent
        } catch {
            [Console]::WriteLine('ERROR')
        }
        [Console]::WriteLine('END')
    }
    Start-Sleep -Seconds 3
}
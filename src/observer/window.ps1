param([int]$GameId, [string]$OutputDir, [int]$Seconds, [int]$ReaderParent = 0)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing,System.Runtime.WindowsRuntime
if (-not ("GameWindow" -as [type])) {
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class GameWindow {
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr handle, IntPtr dc, uint flags);
    [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr handle, out System.Drawing.Rectangle rect);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr handle);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@ -ReferencedAssemblies System.Drawing
}
[void][GameWindow]::SetProcessDPIAware()
$game = Get-Process -Id $GameId
if ($ReaderParent -and (($env:GAL_EXE -and $game.Path -ne $env:GAL_EXE) -or (!$env:GAL_EXE -and $game.ProcessName -ne 'SenrenBanka'))) { throw 'Unexpected game' }
$handle = $game.MainWindowHandle
if (!$handle.ToInt64()) { throw 'No game window' }
$ocrType = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$settings = ''
$topPercent = 65
if ($ReaderParent -and $env:GAL_OCR -and (Test-Path -LiteralPath $env:GAL_OCR)) {
    $settings = [IO.File]::ReadAllText($env:GAL_OCR)
    $options = $settings | ConvertFrom-Json
    if ($options.top -ge 0 -and $options.top -le 90) { $topPercent = [int]$options.top }
}
if ($settings -and $options.language -in @('zh-Hans','ja')) {
    $language = [Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]::new($options.language)
    $engine = $ocrType::TryCreateFromLanguage($language)
    if (!$engine) { [Console]::WriteLine('LANGUAGE'); return }
} else {
    $engine = $ocrType::TryCreateFromUserProfileLanguages()
}
if (!$engine) { throw 'Install a Windows OCR language first' }
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Wait-Operation($operation, [type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}
function Read-ImageText([Drawing.Bitmap]$source) {
    $stream = New-Object IO.MemoryStream
    $source.Save($stream, [Drawing.Imaging.ImageFormat]::Png)
    $stream.Position = 0
    $random = [IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($stream)
    $decoderType = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
    $decoder = Wait-Operation ($decoderType::CreateAsync($random)) $decoderType
    $bitmap = Wait-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap,Windows.Foundation,ContentType=WindowsRuntime])
    $result = Wait-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime])
    $lines = @($result.Lines | ForEach-Object { $_.Text })
    $bitmap.Dispose()
    $random.Dispose()
    $stream.Dispose()
    return $lines
}
$timer = [Diagnostics.Stopwatch]::StartNew()
$previous = $null
$lastPreview = $null
$index = 0
do {
    if ($ReaderParent -and (Test-Path -LiteralPath $env:GAL_PAUSE)) { break }
    if ($ReaderParent -and !(Get-Process -Id $ReaderParent -ErrorAction SilentlyContinue)) { break }
    if ($ReaderParent -and $env:GAL_OCR -and (Test-Path -LiteralPath $env:GAL_OCR) -and [IO.File]::ReadAllText($env:GAL_OCR) -cne $settings) { break }
    if ($game.HasExited) { break }
    if ([GameWindow]::IsIconic($handle)) {
        Start-Sleep -Milliseconds 350
        continue
    }
    $rect = New-Object Drawing.Rectangle
    if (![GameWindow]::GetClientRect($handle, [ref]$rect)) { throw 'Game window closed' }
    $image = New-Object Drawing.Bitmap($rect.Width, $rect.Height)
    $graphics = [Drawing.Graphics]::FromImage($image)
    $dc = $graphics.GetHdc()
    try {
        if (![GameWindow]::PrintWindow($handle, $dc, 3)) { throw 'Window capture failed' }
    } finally {
        $graphics.ReleaseHdc($dc)
        $graphics.Dispose()
    }
    $timestamp = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    $lines = @(Read-ImageText $image)
    $dialogue = @()
    if ($game.ProcessName -eq 'SenrenBanka' -and !$settings) {
        # This game's white outlined subtitles sit in the bottom quarter.
        $box = New-Object Drawing.Rectangle([int]($rect.Width * .235), [int]($rect.Height * .76), [int]($rect.Width * .62), [int]($rect.Height * .235))
        $region = $image.Clone($box, [Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $filter = New-Object Drawing.Imaging.ImageAttributes
        $filter.SetThreshold(0.73)
        $canvas = [Drawing.Graphics]::FromImage($region)
        $target = New-Object Drawing.Rectangle(0, 0, $box.Width, $box.Height)
        $canvas.DrawImage($image, $target, $box.X, $box.Y, $box.Width, $box.Height, [Drawing.GraphicsUnit]::Pixel, $filter)
        $canvas.Dispose()
        $filter.Dispose()
        $dialogue = @(Read-ImageText $region)
        $region.Dispose()
    }
    if ($ReaderParent -and ($settings -or $game.ProcessName -ne 'SenrenBanka')) {
        $y = [int]($rect.Height * $topPercent / 100)
        $box = New-Object Drawing.Rectangle(0, $y, $rect.Width, ($rect.Height - $y))
        $region = $image.Clone($box, [Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $dialogue = @(Read-ImageText $region)
        $region.Dispose()
    }
    $key = ($lines + $dialogue) -join "`n"
    if ($game.ProcessName -eq 'SenrenBanka' -and ($lines -match 'CH\s*APTER')) {
        $key = ($dialogue -ne '0') -join ''
        $key = $key -replace '[〖〗【】〔〕\s]', ''
        if (!$key) { $key = ($lines -notmatch 'CH\s*APTER') -join '' }
    }
    if ($ReaderParent) {
        if ($key -cne $previous) {
            $frame = @{lines=$lines;dialogue=$dialogue;time_ms=$timestamp}
            [Console]::WriteLine(($frame | ConvertTo-Json -Compress))
            $previous = $key
            $index++
        }
        $image.Dispose()
        Start-Sleep -Milliseconds 600
        continue
    }
    # Keep major scene changes even when the visible text stays the same.
    $preview = New-Object Drawing.Bitmap($image, 32, 18)
    $difference = 0
    if ($lastPreview) {
        for ($y = 0; $y -lt 18; $y++) {
            for ($x = 0; $x -lt 32; $x++) {
                $a = $preview.GetPixel($x, $y)
                $b = $lastPreview.GetPixel($x, $y)
                $difference += [Math]::Abs([int]$a.R - $b.R) + [Math]::Abs([int]$a.G - $b.G) + [Math]::Abs([int]$a.B - $b.B)
            }
        }
    }
    if ($null -eq $previous -or $key -cne $previous -or $difference -gt (32 * 18 * 3 * 10)) {
        if ($lastPreview) { $lastPreview.Dispose() }
        $lastPreview = $preview
        $name = 'frame-{0:D4}.png' -f $index
        $image.Save((Join-Path $OutputDir $name), [Drawing.Imaging.ImageFormat]::Png)
        $entry = @{scene_change=($difference -gt (32 * 18 * 3 * 10)); time_ms=$timestamp; frame=$name; lines=$lines; dialogue=$dialogue; title=$game.MainWindowTitle; language=$engine.RecognizerLanguage.LanguageTag}
        Add-Content -LiteralPath (Join-Path $OutputDir 'frames.jsonl') -Value ($entry | ConvertTo-Json -Compress) -Encoding UTF8
        $previous = $key
        $index++
    } else {
        $preview.Dispose()
    }
    $image.Dispose()
    Start-Sleep -Milliseconds 350
} while ($timer.Elapsed.TotalSeconds -lt $Seconds)
if (!$index) { throw 'No frames captured. Restore the game window and retry.' }

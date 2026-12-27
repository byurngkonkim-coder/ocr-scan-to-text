# Windows built-in Korean OCR (Windows.Media.Ocr). Works only in Windows PowerShell 5.1. Called by md_proof.py.
# Reads every *.png in -Dir and writes a .txt with the same name. -Check prints ko-ready when Korean OCR is installed.
param([string]$Dir, [switch]$Check)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Foundation, ContentType = WindowsRuntime]
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language 'ko'))
if ($null -eq $engine) { 'ko-missing'; exit 3 }
if ($Check) { 'ko-ready'; exit 0 }
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Wait-Op($op, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    $task.Wait() | Out-Null
    $task.Result
}
$utf8 = New-Object Text.UTF8Encoding $false
foreach ($f in (Get-ChildItem -LiteralPath $Dir -Filter *.png | Where-Object Length -gt 0)) {
    $stream = $null
    try {
        $file = Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($f.FullName)) ([Windows.Storage.StorageFile])
        $stream = Wait-Op ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Wait-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Wait-Op ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Wait-Op ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $lines = foreach ($l in $result.Lines) { ($l.Words | ForEach-Object { $_.Text }) -join ' ' }
        [IO.File]::WriteAllLines([IO.Path]::ChangeExtension($f.FullName, '.txt'), [string[]]@($lines), $utf8)
    }
    catch { "fail $($f.Name) $($_.Exception.Message)" }
    finally { if ($stream) { $stream.Dispose() } }
}

<#
Makes GiroWatch's app icon from web\assets\logo.png: the black logo on a white rounded tile, so it reads on
light and dark taskbars. Each size is drawn from the full-size logo (no blurry upscaling).

  -Ico   a Windows .ico with 16, 20, 24, 32, 40, 48, 64, 96, 128 and 256 px images (shortcuts, window, taskbar)
  -Png   folder for app-icon-32.png, app-icon-192.png and app-icon-512.png (the page icon in browsers)
#>
param([Parameter(Mandatory)][string]$Ico, [string]$Png)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$logo = [Drawing.Image]::FromFile("$root\web\assets\logo.png")

function New-Tile([int]$size) {
    $bitmap = New-Object Drawing.Bitmap $size, $size, ([Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $g = [Drawing.Graphics]::FromImage($bitmap)
    $g.SmoothingMode = [Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $g.PixelOffsetMode = [Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $g.Clear([Drawing.Color]::Transparent)
    # White rounded square with a faint edge, then the logo at about 74% of the tile.
    $inset = [Math]::Max(0.5, $size * 0.02)
    $edge = $size - 2 * $inset
    $radius = $edge * 0.22
    $path = New-Object Drawing.Drawing2D.GraphicsPath
    $path.AddArc($inset, $inset, 2 * $radius, 2 * $radius, 180, 90)
    $path.AddArc($inset + $edge - 2 * $radius, $inset, 2 * $radius, 2 * $radius, 270, 90)
    $path.AddArc($inset + $edge - 2 * $radius, $inset + $edge - 2 * $radius, 2 * $radius, 2 * $radius, 0, 90)
    $path.AddArc($inset, $inset + $edge - 2 * $radius, 2 * $radius, 2 * $radius, 90, 90)
    $path.CloseFigure()
    $g.FillPath([Drawing.Brushes]::White, $path)
    if ($size -ge 24) { $g.DrawPath((New-Object Drawing.Pen ([Drawing.Color]::FromArgb(40, 0, 0, 0)), ([Math]::Max(1, $size / 128))), $path) }
    $mark = $size * 0.74
    $offset = ($size - $mark) / 2
    $g.DrawImage($logo, [single]$offset, [single]$offset, [single]$mark, [single]$mark)
    $g.Dispose()
    return $bitmap
}

function Get-PngBytes([Drawing.Bitmap]$bitmap) {
    $stream = New-Object IO.MemoryStream
    $bitmap.Save($stream, [Drawing.Imaging.ImageFormat]::Png)
    return , $stream.ToArray()
}

$sizes = 16, 20, 24, 32, 40, 48, 64, 96, 128, 256
$images = foreach ($size in $sizes) { $tile = New-Tile $size; , (Get-PngBytes $tile); $tile.Dispose() }
# .ico layout: header, one 16-byte entry per image, then the PNG images themselves.
$out = New-Object IO.MemoryStream
$writer = New-Object IO.BinaryWriter $out
$writer.Write([UInt16]0); $writer.Write([UInt16]1); $writer.Write([UInt16]$sizes.Count)
$offset = 6 + 16 * $sizes.Count
for ($i = 0; $i -lt $sizes.Count; $i++) {
    $side = if ($sizes[$i] -ge 256) { 0 } else { $sizes[$i] }
    $writer.Write([Byte]$side); $writer.Write([Byte]$side); $writer.Write([Byte]0); $writer.Write([Byte]0)
    $writer.Write([UInt16]1); $writer.Write([UInt16]32); $writer.Write([UInt32]$images[$i].Length); $writer.Write([UInt32]$offset)
    $offset += $images[$i].Length
}
foreach ($image in $images) { $writer.Write($image) }
$writer.Flush()
New-Item -ItemType Directory -Force (Split-Path $Ico) | Out-Null
[IO.File]::WriteAllBytes($Ico, $out.ToArray())

if ($Png) {
    foreach ($size in 32, 192, 512) {
        $tile = New-Tile $size
        $tile.Save((Join-Path $Png "app-icon-$size.png"), [Drawing.Imaging.ImageFormat]::Png)
        $tile.Dispose()
    }
}
$logo.Dispose()

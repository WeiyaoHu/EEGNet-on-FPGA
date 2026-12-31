# Windows host for the optimized bitstream. The board must be reset between runs.
param(
    [Parameter(Mandatory=$true)][string]$Port,
    [ValidateSet(3000000,4000000,6000000,12000000)][int]$Baud = 6000000,
    [ValidateSet(0,1,2)][int]$Window = 2,
    [switch]$CheckFixed
)
$ErrorActionPreference = "Stop"
if ($Window -eq 0 -and $Baud -gt 6000000) {
    throw "At 12 Mbaud, use Window 1 or 2 to prevent input overrun."
}

$build = Join-Path $PSScriptRoot 'build'
$frames = [IO.File]::ReadAllBytes((Join-Path $build 'frames.bin'))
$count = 281
$frameSize = 16505
if ($frames.Length -ne $count * $frameSize) { throw "Run frames.py first." }
if ($CheckFixed) {
    $ref = Import-Csv -LiteralPath (Join-Path $build 'fixed.csv')
    if ($ref.Count -ne $count) { throw "Run compare.py first." }
}
$out = Join-Path $build ("run_{0}_w{1}_{2}.csv" -f $Baud,$Window,(Get-Date -Format 'yyyyMMdd_HHmmss_fff'))
$result = [int[]]::new($count)
$elapsed = [double[]]::new($count)
$sent = 0
$ser = [IO.Ports.SerialPort]::new($Port,$Baud,[IO.Ports.Parity]::None,8,[IO.Ports.StopBits]::One)
$ser.ReadTimeout = 2000
$ser.WriteTimeout = 3000
$ser.WriteBufferSize = 65536
$ser.ReadBufferSize = 4096
try {
    $ser.Open()
    Start-Sleep -Milliseconds 250
    $ser.DiscardInBuffer()
    $clock = [Diagnostics.Stopwatch]::StartNew()
    if ($Window -eq 0) {
        # Drain replies while the OS streams the entire input in the background.
        $pending = $ser.BaseStream.WriteAsync($frames,0,$frames.Length)
    }
    for ($i = 0; $i -lt $count; $i++) {
        while ($Window -gt 0 -and $sent -lt $count -and $sent -lt $i + $Window) {
            $ser.Write($frames,$frameSize * $sent,$frameSize)
            $sent++
        }
        $hdr = $ser.ReadByte()
        $id = 256 * $ser.ReadByte() + $ser.ReadByte()
        $pred = $ser.ReadByte()
        $elapsed[$i] = $clock.Elapsed.TotalMilliseconds
        if ($hdr -ne 0x55 -or $id -ne $i -or $pred -notin 0,1,2,3) {
            throw "Invalid reply at trial $i (header=$hdr id=$id pred=$pred). Reset before retrying."
        }
        $result[$i] = $pred
    }
    $clock.Stop()
    if ($Window -eq 0) { [void]$pending.GetAwaiter().GetResult() }
} finally {
    $ser.Dispose()
}

$hits = $mismatches = $prev = 0
$rows = for ($i = 0; $i -lt $count; $i++) {
    if ($result[$i] -eq $frames[$frameSize * $i + 3]) { $hits++ }
    if ($CheckFixed -and ($ref[$i].trial -ne "$i" -or $ref[$i].pred -ne "$($result[$i])")) {
        $mismatches++
    }
    [pscustomobject]@{
        trial = $i
        pred = $result[$i]
        elapsed_ms = $elapsed[$i]
        interval_ms = $elapsed[$i] - $prev
    }
    $prev = $elapsed[$i]
}
$rows | Export-Csv -LiteralPath $out -NoTypeInformation -Encoding utf8 -NoClobber
"Baud=$Baud Window=$Window Correct=$hits/$count Total_ms=$prev Mean_interval_ms=$($prev/$count)"
"Results: $out"
if ($CheckFixed) {
    if ($mismatches) { throw "$mismatches predictions differ from the fixed-point model." }
    "All predicted classes match the fixed-point model."
}

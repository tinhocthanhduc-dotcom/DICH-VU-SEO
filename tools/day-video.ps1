<#
Đẩy video thành phẩm từ máy dựng (D:\video-kit) vào đúng mục VID-<id> của app Marketing, qua cổng 8025 trong mạng
cửa hàng (việc #21, 30/12/2026). Chỉ chạy khi máy đang dùng mạng cửa hàng. Không cần cài thêm gì: dùng curl.exe có sẵn
trong Windows 10/11.

Cách dùng (mở PowerShell trong D:\video-kit):
    powershell -ExecutionPolicy Bypass -File day-video.ps1                      # đẩy mọi file mới trong out\
    powershell -ExecutionPolicy Bypass -File day-video.ps1 out\VID-12_l6370.mp4  # đẩy một file

Tên file phải có mã VID-<số> (ví dụ VID-12_l6370.mp4). Không có mã thì bỏ qua, không đoán.
Khóa đặt trong file day-video.env cạnh script (dòng VIDEO_PUSH_TOKEN=...), hoặc biến môi trường VIDEO_PUSH_TOKEN.
Có thể đổi địa chỉ cổng bằng dòng VIDEO_PUSH_URL=http://192.168.10.200:8025.

Video tải lên chỉ về "Chờ duyệt": anh vẫn bấm Duyệt trong app thì mới đăng. File gốc giữ nguyên ở out\.
File đã đẩy xong ghi vào out\da-day.txt, lần sau không đẩy lại (xóa dòng trong file đó nếu muốn đẩy lại).
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Files,
    [string]$ThuMuc = ""
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path

function Read-Env {
    $cfg = @{ VIDEO_PUSH_URL = "http://192.168.10.200:8025"; VIDEO_PUSH_TOKEN = $env:VIDEO_PUSH_TOKEN }
    $f = Join-Path $Here "day-video.env"
    if (Test-Path $f) {
        foreach ($line in Get-Content -Encoding UTF8 $f) {
            if ($line -match '^\s*([A-Z_]+)\s*=\s*(.*?)\s*$') { $cfg[$Matches[1]] = $Matches[2] }
        }
    }
    return $cfg
}

$cfg = Read-Env
$Base = $cfg.VIDEO_PUSH_URL.TrimEnd("/")
$Token = $cfg.VIDEO_PUSH_TOKEN
if (-not $Token) {
    Write-Host "Chưa có khóa. Tạo file day-video.env cạnh script, ghi dòng VIDEO_PUSH_TOKEN=<khóa trên Z2>." -ForegroundColor Red
    exit 1
}
$Curl = if ($env:SystemRoot) { Join-Path $env:SystemRoot "System32\curl.exe" } else { "curl" }
if ($env:SystemRoot -and -not (Test-Path $Curl)) { $Curl = "curl.exe" }

# Khóa ghi vào file tạm rồi đưa curl bằng -H @file, để khóa không hiện trên dòng lệnh.
$HeaderFile = [System.IO.Path]::GetTempFileName()
[System.IO.File]::WriteAllText($HeaderFile, "Authorization: Bearer $Token`r`n", (New-Object System.Text.UTF8Encoding $false))

function Invoke-Z2 {
    param([string]$Method, [string]$Path, [string[]]$Form = @(), [string]$ChunkFile = "")
    $out = [System.IO.Path]::GetTempFileName()
    $ErrorActionPreference = "Continue"   # curl ghi lỗi mạng ra stderr: không để PowerShell 5.1 coi là lỗi dừng script
    try {
        $cargs = @("-s", "-S", "--max-time", "120", "-o", $out, "-w", "%{http_code}", "-H", "@$HeaderFile")
        if ($Method -eq "POST") {
            foreach ($kv in $Form) { $cargs += @("--form-string", $kv) }
            $cargs += @("-F", "chunk=@$ChunkFile;filename=phan;type=application/octet-stream")
        }
        $code = & $Curl @cargs "$Base$Path" 2>$null
        $body = if (Test-Path $out) { [System.IO.File]::ReadAllText($out, [System.Text.Encoding]::UTF8) } else { "" }
        $json = $null
        try { if ($body) { $json = $body | ConvertFrom-Json } } catch { }
        return @{ Code = [int]("0" + ($code -replace '\D', '')); Json = $json }
    } finally {
        Remove-Item -Force -ErrorAction SilentlyContinue $out
    }
}

function Get-UploadId([System.IO.FileInfo]$f) {
    # Cùng file (tên, cỡ, giờ sửa) thì cùng mã: chạy lại script là Z2 cho tải tiếp chỗ đã dừng.
    $md5 = [System.Security.Cryptography.MD5]::Create()
    $raw = [System.Text.Encoding]::UTF8.GetBytes("$($f.FullName)|$($f.Length)|$($f.LastWriteTimeUtc.Ticks)")
    return ([System.BitConverter]::ToString($md5.ComputeHash($raw)) -replace "-", "").ToLower()
}

function Push-One([System.IO.FileInfo]$f, [string]$Log) {
    if ($f.Name -notmatch '(?i)VID-(\d+)') {
        Write-Host "  Bỏ qua $($f.Name): tên file không có mã VID-<số>." -ForegroundColor Yellow
        return $false
    }
    $ref = "VID-$($Matches[1])"
    $info = Invoke-Z2 "GET" "/api/video/$ref"
    if ($info.Code -ne 200) {
        $msg = if ($info.Json) { $info.Json.loi } else { "Z2 trả mã $($info.Code)" }
        Write-Host "  $ref : $msg" -ForegroundColor Red
        return $false
    }
    if (-not $info.Json.nhan_file) {
        Write-Host "  $ref ($($info.Json.trang_thai)) đã đăng hoặc đã bỏ, không nhận file nữa." -ForegroundColor Yellow
        return $false
    }
    $chunk = [int64]$info.Json.phan
    $size = $f.Length
    $total = [int][Math]::Max(1, [Math]::Ceiling($size / $chunk))
    $uid = Get-UploadId $f
    $name = $ref + $f.Extension.ToLower()
    Write-Host "  $ref : $($info.Json.tieu_de) <- $($f.Name) ($([Math]::Round($size / 1MB, 1)) MB, $total phần)"

    $tmp = [System.IO.Path]::GetTempFileName()
    $fs = [System.IO.File]::OpenRead($f.FullName)
    try {
        $buf = New-Object byte[] $chunk
        $i = 0
        $tries = 0
        while ($i -lt $total) {
            $fs.Position = [int64]$i * $chunk
            $n = $fs.Read($buf, 0, $buf.Length)
            $part = New-Object byte[] $n
            [Array]::Copy($buf, $part, $n)
            [System.IO.File]::WriteAllBytes($tmp, $part)
            $form = @("upload_id=$uid", "index=$i", "total=$total", "size=$size", "name=$name")
            $r = Invoke-Z2 "POST" "/api/video/$ref/phan" $form $tmp
            if ($r.Code -eq 200 -and $r.Json) {
                $tries = 0
                if ($r.Json.done) { break }
                $i = [int]$r.Json.next   # Z2 báo phần cần gửi tiếp (kể cả khi chạy lại sau lúc mất mạng)
                Write-Progress -Activity "Đẩy $ref" -Status "$i/$total phần" -PercentComplete ([int](100 * $i / $total))
                continue
            }
            $msg = if ($r.Json -and $r.Json.loi) { $r.Json.loi } else { "mất kết nối (mã $($r.Code))" }
            if ($r.Code -ge 400 -and $r.Code -lt 500) {
                Write-Host "  $ref : $msg" -ForegroundColor Red
                return $false
            }
            $tries++
            if ($tries -gt 8) {
                Write-Host "  $ref : $msg. Chạy lại script để tải tiếp chỗ đã dừng." -ForegroundColor Red
                return $false
            }
            Start-Sleep -Seconds ([Math]::Min(30, 2 * $tries))
        }
    } finally {
        $fs.Close()
        Remove-Item -Force -ErrorAction SilentlyContinue $tmp
        Write-Progress -Activity "Đẩy $ref" -Completed
    }

    # Chờ Z2 kiểm khung hình + nén (thường dưới 1 phút).
    for ($k = 0; $k -lt 36; $k++) {
        Start-Sleep -Seconds 5
        $s = Invoke-Z2 "GET" "/api/video/$ref"
        if ($s.Code -ne 200 -or -not $s.Json) { continue }
        if ($s.Json.loi) {
            Write-Host "  $ref : Z2 không nhận file: $($s.Json.loi)" -ForegroundColor Red
            return $false
        }
        if (-not $s.Json.dang_xu_ly -and $s.Json.co_file) { break }
    }
    Add-Content -Encoding UTF8 $Log ("{0:yyyy-MM-dd HH:mm}`t{1}`t{2}" -f (Get-Date), $ref, $f.Name)
    Write-Host "  $ref : xong, đang chờ anh duyệt trong app Marketing." -ForegroundColor Green
    return $true
}

try {
    if (-not $ThuMuc) { $ThuMuc = if (Test-Path (Join-Path $Here "out")) { Join-Path $Here "out" } else { $Here } }
    $Log = Join-Path $ThuMuc "da-day.txt"
    $done = if (Test-Path $Log) { Get-Content -Encoding UTF8 $Log | ForEach-Object { ($_ -split "`t")[2] } } else { @() }

    $health = Invoke-Z2 "GET" "/health"
    if ($health.Code -ne 200) {
        Write-Host "Không gọi được $Base. Script chỉ chạy khi máy đang dùng mạng cửa hàng (cổng 8025)." -ForegroundColor Red
        exit 1
    }

    if ($Files -and $Files.Count -gt 0) {
        $list = $Files | ForEach-Object { Get-Item -LiteralPath $_ }
    } else {
        $list = Get-ChildItem -LiteralPath $ThuMuc -File |
            Where-Object { $_.Extension -match '(?i)^\.(mp4|mov|m4v)$' -and $_.Name -match '(?i)VID-\d+' -and $done -notcontains $_.Name } |
            Sort-Object LastWriteTime
    }
    if (-not $list) { Write-Host "Không có file mới để đẩy trong $ThuMuc."; exit 0 }

    $ok = 0; $fail = 0
    foreach ($f in $list) { if (Push-One $f $Log) { $ok++ } else { $fail++ } }
    Write-Host "Xong: $ok file đã đẩy, $fail file lỗi/bỏ qua."
    if ($fail -gt 0) { exit 2 }
} finally {
    Remove-Item -Force -ErrorAction SilentlyContinue $HeaderFile
}

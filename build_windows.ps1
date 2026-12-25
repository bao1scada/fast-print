$ErrorActionPreference = "Stop"

Write-Host "=== Dong goi FastPrint Portable (Windows --onedir) ===" -ForegroundColor Cyan

# 1. Tai SumatraPDF 64-bit portable neu chua co
New-Item -ItemType Directory -Force -Path "bin" | Out-Null
$sumatraExe = "bin\SumatraPDF.exe"

if (-not (Test-Path $sumatraExe) -or ((Get-Item $sumatraExe).Length -lt 1000000)) {
    $urls = @(
        "https://www.sumatrapdfreader.org/dl/rel/3.6.1/SumatraPDF-3.6.1-64.zip",
        "https://www.sumatrapdfreader.org/dl/rel/3.5.2/SumatraPDF-3.5.2-64.zip"
    )
    $zipPath = "bin\sumatra_dl.zip"
    $downloaded = $false
    foreach ($url in $urls) {
        try {
            Write-Host "Dang tai SumatraPDF tu: $url"
            Invoke-WebRequest -Uri $url -OutFile $zipPath -UserAgent "Mozilla/5.0" -TimeoutSec 120
            if ((Test-Path $zipPath) -and ((Get-Item $zipPath).Length -gt 1000000)) {
                $downloaded = $true
                break
            }
        } catch {
            Write-Warning "Khong tai duoc tu $url : $_"
        }
    }
    if (-not $downloaded) {
        throw "Khong the tai SumatraPDF portable tu ca 2 link chinh thuc!"
    }
    $extractDir = "bin\sumatra_tmp"
    if (Test-Path $extractDir) { Remove-Item -Recurse -Force $extractDir }
    Expand-Archive -Path $zipPath -DestinationPath $extractDir -Force
    $found = Get-ChildItem -Path $extractDir -Filter "SumatraPDF*.exe" -Recurse | Select-Object -First 1
    if (-not $found) { throw "Khong tim thay file SumatraPDF*.exe trong goi zip!" }
    Copy-Item -Path $found.FullName -Destination $sumatraExe -Force
    Remove-Item -Recurse -Force $extractDir
    Remove-Item -Force $zipPath
    Write-Host "Da chuan bi $sumatraExe ($([math]::Round((Get-Item $sumatraExe).Length / 1MB, 2)) MB)" -ForegroundColor Green
}

# 2. Chay pytest truoc khi dong goi
python -m pytest -v

# 3. Build PyInstaller --onedir
if (Test-Path "dist\FastPrint") { Remove-Item -Recurse -Force "dist\FastPrint" }
python -m PyInstaller FastPrint.spec --noconfirm

# 4. Copy HUONG_DAN_SU_DUNG.txt ra ngay canh FastPrint.exe
Copy-Item -Path "HUONG_DAN_SU_DUNG.txt" -Destination "dist\FastPrint\HUONG_DAN_SU_DUNG.txt" -Force
Copy-Item -Path "FastPrint.exe.config" -Destination "dist\FastPrint\FastPrint.exe.config" -Force

# 5. Kiem tra self-test tren ban .exe dong goi
Write-Host "Dang chay FastPrint.exe --self-test..." -ForegroundColor Cyan
$proc = Start-Process -FilePath "dist\FastPrint\FastPrint.exe" -ArgumentList "--self-test" -Wait -PassThru
if ($proc.ExitCode -ne 0) {
    throw "FastPrint.exe --self-test that bai (exit code $($proc.ExitCode))"
}
$jsonPath = "dist\FastPrint\logs\self_test.json"
if (-not (Test-Path $jsonPath)) { throw "Khong thay $jsonPath sau khi chay --self-test!" }
$selfTestOut = Get-Content -Path $jsonPath -Raw -Encoding UTF8
Write-Host "Self-test OK: $selfTestOut" -ForegroundColor Green
Remove-Item -Recurse -Force "dist\FastPrint\logs", "dist\FastPrint\cache" -ErrorAction SilentlyContinue

# 6. Nen thanh dist\FastPrint_Portable.zip
$outZip = "dist\FastPrint_Portable.zip"
if (Test-Path $outZip) { Remove-Item -Force $outZip }
Compress-Archive -Path "dist\FastPrint\*" -DestinationPath $outZip -CompressionLevel Optimal
Write-Host "Hoan tat! File xuat ra: $outZip ($([math]::Round((Get-Item $outZip).Length / 1MB, 2)) MB)" -ForegroundColor Green

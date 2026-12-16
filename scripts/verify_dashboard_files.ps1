# Verify web dashboard files exist (run from repo root on Windows).
$root = Split-Path -Parent $PSScriptRoot
$required = @(
    "sattrack\live.py",
    "sattrack\status_store.py",
    "sattrack\web\app.py",
    "sattrack\pass_image.py",
    "sattrack\meteor_channels.py",
    "sattrack\radio_waterfall.py",
    "sattrack\web\pass_monitor.py",
    "sattrack\web\pass_archive.py",
    "sattrack\web\static\archive.html",
    "sattrack\web\static\css\archive.css",
    "sattrack\web\static\js\archive.js",
    "sattrack\web\static\js\satellite-models.js",
    "sattrack\web\static\satellites\25544.glb",
    "sattrack\web\static\satellites\57166.glb",
    "sattrack\web\static\satellites\43017.glb",
    "sattrack\web\static\satellites\27607.glb",
    "sattrack\web\static\satellites\39444.glb",
    "sattrack\web\static\satellites\generic.glb",
    "sattrack\web\static\satellites\25544.png",
    "sattrack\web\static\satellites\57166.png",
    "sattrack\web\static\satellites\43017.png",
    "sattrack\web\static\satellites\27607.png",
    "sattrack\web\static\satellites\39444.png",
    "sattrack\web\static\satellites\generic.png",
    "sattrack\web\static\index.html",
    "sattrack\web\static\css\style.css",
    "sattrack\web\static\js\app.js",
    "sattrack\web\static\js\earth.js",
    "sattrack\web\static\js\pass-monitor.js",
    "sattrack\web\static\js\aircraft-models.js",
    "sattrack\web\static\images\blue-marble.jpg",
    "sattrack\web\static\images\black-marble.jpg",
    "sattrack\web\static\aircraft\NOTICE.txt",
    "sattrack\web\static\aircraft\B738.glb",
    "sattrack\web\static\aircraft\C172.glb",
    "sattrack\data\aircraft_types.idx.gz",
    "sattrack\data\aircraft_types.json",
    "run.py",
    "requirements.txt"
)
Write-Host "Checking $root ..."
$missing = @()
foreach ($rel in $required) {
    $p = Join-Path $root $rel
    if (Test-Path $p) {
        $i = Get-Item $p
        Write-Host "  OK  $($i.Length) bytes  $rel"
    } else {
        Write-Host "  MISSING  $rel" -ForegroundColor Red
        $missing += $rel
    }
}
if ($missing.Count) {
    Write-Host "`nMissing $($missing.Count) file(s)." -ForegroundColor Red
    exit 1
}
Write-Host "`nAll dashboard files present."

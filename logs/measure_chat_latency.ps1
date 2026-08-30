$ErrorActionPreference = 'Continue'
$root = 'C:\Users\Navya\Desktop\Rag1\Rag1'
$py = "$root\venv\Scripts\python.exe"
$base = 'http://127.0.0.1:8000'

$proc = Start-Process -FilePath $py -ArgumentList '-m','uvicorn','backend.app:app','--host','127.0.0.1','--port','8000' -WorkingDirectory $root -RedirectStandardOutput "$root\logs\uvicorn_out.log" -RedirectStandardError "$root\logs\uvicorn_err.log" -PassThru

$up = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 1
    try {
        $null = Invoke-RestMethod -Uri "$base/health" -Method Get -TimeoutSec 5
        $up = $true
        break
    } catch { }
}
if (-not $up) {
    Write-Output "SERVER DID NOT START"
    Get-Content "$root\logs\uvicorn_err.log" -Tail 20
    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    exit 1
}

Write-Output "INDEXING..."
$r = Invoke-RestMethod -Uri "$base/knowledge/index" -Method Post -TimeoutSec 600
Write-Output "INDEX done: chunks=$($r.chunks_uploaded)"

$body = @{ question = "What is the company leave policy about casual leave?" } | ConvertTo-Json

$sw = [System.Diagnostics.Stopwatch]::StartNew()
$r = Invoke-RestMethod -Uri "$base/knowledge/chat" -Method Post -Body $body -ContentType 'application/json' -TimeoutSec 600
$sw.Stop()
Write-Output "CHAT #1 (cold, includes CrossEncoder model load): $([math]::Round($sw.Elapsed.TotalSeconds))s"
Write-Output "answer chars: $($r.answer.Length) citations: $($r.citations -join ' | ')"

$sw = [System.Diagnostics.Stopwatch]::StartNew()
$r = Invoke-RestMethod -Uri "$base/knowledge/chat" -Method Post -Body $body -ContentType 'application/json' -TimeoutSec 600
$sw.Stop()
Write-Output "CHAT #2 (warm): $([math]::Round($sw.Elapsed.TotalSeconds))s"
Write-Output "answer chars: $($r.answer.Length) citations: $($r.citations -join ' | ')"

Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
Write-Output "SERVER STOPPED"

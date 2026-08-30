$ErrorActionPreference = 'Continue'
$root = 'C:\Users\Navya\Desktop\Rag1\Rag1'
$py = "$root\venv\Scripts\python.exe"
$base = 'http://127.0.0.1:8000'

$proc = Start-Process -FilePath $py -ArgumentList '-m','uvicorn','backend.app:app','--host','127.0.0.1','--port','8000' -WorkingDirectory $root -RedirectStandardOutput "$root\logs\uvicorn_out.log" -RedirectStandardError "$root\logs\uvicorn_err.log" -PassThru
Write-Output "SERVER PID: $($proc.Id)"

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
    exit 1
}
Write-Output "HEALTH: Healthy"

try {
    $r = Invoke-RestMethod -Uri "$base/knowledge/documents" -Method Get -TimeoutSec 60
    Write-Output "DOCUMENTS: total=$($r.total_documents) pages=$($r.pages_loaded) chunks=$($r.total_chunks)"
} catch {
    Write-Output "DOCUMENTS FAILED: $($_.Exception.Message)"
}

$sw = [System.Diagnostics.Stopwatch]::StartNew()
try {
    $r = Invoke-RestMethod -Uri "$base/knowledge/index" -Method Post -TimeoutSec 600
    $sw.Stop()
    Write-Output "INDEX OK: documents=$($r.documents) pages=$($r.pages_loaded) chunks=$($r.chunks_uploaded) in $([math]::Round($sw.Elapsed.TotalSeconds))s"
} catch {
    $sw.Stop()
    Write-Output "INDEX FAILED (after $([math]::Round($sw.Elapsed.TotalSeconds))s): $($_.Exception.Message)"
}

$sw = [System.Diagnostics.Stopwatch]::StartNew()
try {
    $body = @{ question = "What is the company leave policy about casual leave?" } | ConvertTo-Json
    $r = Invoke-RestMethod -Uri "$base/knowledge/chat" -Method Post -Body $body -ContentType 'application/json' -TimeoutSec 600
    $sw.Stop()
    Write-Output "CHAT OK (in $([math]::Round($sw.Elapsed.TotalSeconds))s): answer=$($r.answer)"
    Write-Output "CHAT citations: $($r.citations -join ' | ')"
    Write-Output "CHAT citation_details count: $($r.citation_details.Count)"
} catch {
    $sw.Stop()
    Write-Output "CHAT FAILED (after $([math]::Round($sw.Elapsed.TotalSeconds))s): $($_.Exception.Message)"
}

$sw = [System.Diagnostics.Stopwatch]::StartNew()
try {
    $body = @{ question = "Who is the HR Director and what is their email?" } | ConvertTo-Json
    $r = Invoke-RestMethod -Uri "$base/agent/chat" -Method Post -Body $body -ContentType 'application/json' -TimeoutSec 900
    $sw.Stop()
    Write-Output "AGENT OK (in $([math]::Round($sw.Elapsed.TotalSeconds))s): answer=$($r.answer)"
    Write-Output "AGENT action=$($r.agent_action) citations=$($r.citations -join ' | ')"
} catch {
    $sw.Stop()
    Write-Output "AGENT FAILED (after $([math]::Round($sw.Elapsed.TotalSeconds))s): $($_.Exception.Message)"
}

Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
Write-Output "SERVER STOPPED"

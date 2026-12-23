# Recommended local Ollama environment settings for 16 GB RAM (Phase 6.3)
# Dot-source before starting `ollama serve`:
#   . .\scripts\ollama_env.ps1

$env:OLLAMA_FLASH_ATTENTION = "1"
$env:OLLAMA_KV_CACHE_TYPE = "q8_0"
$env:OLLAMA_MAX_LOADED_MODELS = "1"
$env:OLLAMA_NUM_PARALLEL = "1"
$env:OLLAMA_KEEP_ALIVE = "5m"

Write-Host "Ollama environment configured for 16 GB local operation:"
Write-Host "  OLLAMA_FLASH_ATTENTION=$env:OLLAMA_FLASH_ATTENTION"
Write-Host "  OLLAMA_KV_CACHE_TYPE=$env:OLLAMA_KV_CACHE_TYPE"
Write-Host "  OLLAMA_MAX_LOADED_MODELS=$env:OLLAMA_MAX_LOADED_MODELS"
Write-Host "  OLLAMA_NUM_PARALLEL=$env:OLLAMA_NUM_PARALLEL"
Write-Host "  OLLAMA_KEEP_ALIVE=$env:OLLAMA_KEEP_ALIVE"

param(
    [switch]$IndexOnly,
    [string]$Python = 'python',
    [string]$ModelHost = 'https://huggingface.co'
)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
New-Item -ItemType Directory -Path runs -Force | Out-Null

function Get-VerifiedFile([string]$Url, [string]$File, [string]$Digest) {
    if (!(Test-Path -LiteralPath $File)) {
        & curl.exe -fLsS --retry 5 -C - -o "$File.part" $Url
        if ($LASTEXITCODE -ne 0) { throw "Download failed: $File" }
        if ((Get-FileHash -LiteralPath "$File.part").Hash -ne $Digest) {
            throw "SHA256 mismatch: $File.part"
        }
        Move-Item -LiteralPath "$File.part" -Destination $File
    } elseif ((Get-FileHash -LiteralPath $File).Hash -ne $Digest) {
        throw "SHA256 mismatch: $File"
    }
}

New-Item -ItemType Directory -Path runs/e5 -Force | Out-Null
Get-VerifiedFile "$ModelHost/Xenova/multilingual-e5-small/resolve/main/onnx/model_int8.onnx" "runs/e5/model_int8.onnx" '4d24e2bc01a447951524466ef533e52944bf48509e6552810bcee1a2711cb02c'
Get-VerifiedFile "$ModelHost/Xenova/multilingual-e5-small/resolve/main/tokenizer.json" "runs/e5/tokenizer.json" '0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39'
& $Python -m pip install --only-binary=:all: --target runs/rag-runtime sqlite-vec==0.1.9 onnxruntime==1.32.0 tokenizers==0.21.4
if ($LASTEXITCODE -ne 0) { throw 'Vector index installation failed' }
& $Python -m pip install --prefer-binary --target runs/rag-runtime -r requirements-rag.txt
if ($LASTEXITCODE -ne 0) { throw 'Chinese and Japanese tokenizer installation failed' }

& $Python -c "import sys,pathlib; pathlib.Path('runs/python-path.txt').write_text(sys.executable,encoding='utf-8-sig')"
if ($IndexOnly) { return }

& $Python -m pip install --only-binary=:all: -r requirements-play.txt
if ($LASTEXITCODE -ne 0) { throw 'Knowledge agent installation failed' }

$wheel = 'llama_cpp_python-0.3.37-py3-none-win_amd64.whl'
Get-VerifiedFile "https://github.com/abetlen/llama-cpp-python/releases/download/v0.3.37-cu130/$wheel" "runs/$wheel" 'f69bfa0cc23bcdf7ff1f3381c4b92d91667cb1b546a5312d939241426c150522'
& $Python -m pip install --only-binary=:all: --target runs/qwen-cuda "runs/$wheel"
if ($LASTEXITCODE -ne 0) { throw 'CUDA runtime installation failed' }

& $Python -m pip install --only-binary=:all: --target runs/cuda13 nvidia-cublas==13.0.2.14 nvidia-cuda-runtime==13.0.96
if ($LASTEXITCODE -ne 0) { throw 'NVIDIA libraries installation failed' }

$model = 'Qwen3.5-9B-Q5_K_M.gguf'
Get-VerifiedFile "$ModelHost/unsloth/Qwen3.5-9B-GGUF/resolve/main/$model" "runs/$model" 'dc2a39aef291f91a9116ad214058da0d86eb648743a124bd8c333787c4b9c91c'
& $Python -X utf8 -c "from src.local_qwen import ask; print(ask('Reply with OK', 16))"
if ($LASTEXITCODE -ne 0) { throw 'Local model test failed' }

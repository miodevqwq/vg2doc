@echo off
REM 启动本地视觉服务（llama.cpp + 任意多模态 GGUF），供 vg2doc 的视觉标注阶段使用。
REM 适用于「不想用云端视觉接口、想完全本地跑」的场景；用 DeepSeek 等云端接口时不需要它。
REM
REM 用法：先把下面三个路径改成你自己的，或者设成同名环境变量。
REM
REM   set VISION_EXE=C:\path\to\llama-server.exe
REM   set VISION_GGUF=C:\path\to\model-Q4_K_M.gguf
REM   set VISION_MMPROJ=C:\path\to\mmproj-Q8_0.gguf
REM   start-vision.cmd
setlocal

if "%VISION_EXE%"==""   set "VISION_EXE=llama-server.exe"
if "%VISION_GGUF%"==""  set "VISION_GGUF=models\model-Q4_K_M.gguf"
if "%VISION_MMPROJ%"=="" set "VISION_MMPROJ=models\mmproj-Q8_0.gguf"
if "%VISION_PORT%"==""  set "VISION_PORT=8080"

if not exist "%VISION_EXE%" (
  echo [错误] 找不到 llama-server：%VISION_EXE%
  echo        请设置环境变量 VISION_EXE，或修改本脚本。
  exit /b 1
)
if not exist "%VISION_GGUF%" (
  echo [错误] 找不到模型文件：%VISION_GGUF%
  echo        请设置环境变量 VISION_GGUF。
  exit /b 1
)

powershell -NoProfile -Command "try { $null = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:%VISION_PORT%/v1/models; Write-Host '已有视觉服务在 :%VISION_PORT%，直接复用。'; exit 0 } catch { exit 1 }"
if errorlevel 1 (
  echo 正在启动本地视觉服务 :%VISION_PORT% ...
  start "vg2doc-vision" /min /LOW "%VISION_EXE%" ^
    --model "%VISION_GGUF%" --mmproj "%VISION_MMPROJ%" ^
    --port %VISION_PORT% --host 127.0.0.1 --ctx-size 8192 --jinja -ngl 99 -sm layer
  powershell -NoProfile -Command "$ok=$false; for ($i=0; $i -lt 60; $i++) { try { $r=Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:%VISION_PORT%/v1/models; if ($r.StatusCode -eq 200) { $ok=$true; break } } catch {}; Start-Sleep -Seconds 1 }; if ($ok) { Write-Host '视觉服务就绪。' } else { Write-Host '[警告] 60 秒内未就绪，检查路径与模型文件。' }"
)
endlocal

Write-Host "`n===== SYSTEM ====="
Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer,Model,@{N="RAM_GB";E={[math]::Round($_.TotalPhysicalMemory/1GB,2)}}
Write-Host "`n===== CPU ====="
Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors
Write-Host "`n===== GPU ====="
Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion
Write-Host "`n===== NVIDIA VRAM ====="
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { nvidia-smi --query-gpu=name,memory.total,memory.free --format=csv } else { Write-Host "NVIDIA SMI unavailable" }
Write-Host "`n===== STORAGE ====="
Get-Volume | Where-Object DriveLetter | Select-Object DriveLetter,@{N="Free_GB";E={[math]::Round($_.SizeRemaining/1GB,2)}},@{N="Total_GB";E={[math]::Round($_.Size/1GB,2)}}
Write-Host "`n===== PYTHON / GIT ====="
python --version
git --version

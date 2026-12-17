# Gera ExtraiProcesso.exe na raiz do projeto (arquivo único, sem instalação no destino)
Set-Location $PSScriptRoot
# Remove do PATH pastas de outros usuários (sem permissão) que quebram a busca de DLLs
$env:PATH = (($env:PATH -split ";") | Where-Object { $_ -notmatch "\\Users\\(?!$env:USERNAME)" -or $_ -match "\\Users\\$env:USERNAME" }) -join ";"

# Nao gera executavel com teste quebrado
foreach ($suite in "testes_projudi\run_tests.py", "testes_coleta\run_tests.py") {
  python -I "$PSScriptRoot\$suite"
  if ($LASTEXITCODE -ne 0) { Write-Host "Testes falharam em $suite. Executavel NAO gerado."; exit 1 }
}

python -m PyInstaller --noconfirm --clean --onefile --windowed `
  --distpath . --workpath build --specpath build `
  --name ExtraiProcesso `
  --collect-all customtkinter `
  --collect-submodules projudi `
  --collect-data selenium `
  --hidden-import selenium `
  --hidden-import selenium.webdriver `
  --hidden-import selenium.webdriver.chrome `
  --hidden-import selenium.webdriver.chrome.options `
  --hidden-import selenium.webdriver.chrome.service `
  --hidden-import selenium.webdriver.chrome.webdriver `
  --hidden-import selenium.webdriver.common.by `
  --hidden-import selenium.webdriver.support.ui `
  --hidden-import selenium.webdriver.support.expected_conditions `
  --add-data "$PSScriptRoot\fontes;fontes" `
  --exclude-module pytesseract --exclude-module fastapi --exclude-module uvicorn `
  --exclude-module pandas --exclude-module numpy --exclude-module matplotlib --exclude-module pymupdf_layout --exclude-module pymupdf4llm `
  "$PSScriptRoot\painel_app.py"
$resultado = $LASTEXITCODE

Remove-Item -Recurse -Force build -ErrorAction SilentlyContinue
if ($resultado -ne 0) { Write-Host "PyInstaller falhou (codigo $resultado)."; exit $resultado }

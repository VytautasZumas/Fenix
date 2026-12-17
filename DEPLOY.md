# Guia de Instalação e Execução — Fênix

Ferramenta forense de recuperação de carteiras de criptomoedas a partir de seeds/backups
apreendidos. Roda como **aplicação desktop offline** (janela nativa, sem navegador e sem
expor porta de rede). Funciona em **macOS** (desenvolvimento) e **Windows** (delegacias).

## 1. Pré-requisitos

- **Python 3.9+** (recomendado 3.11+ no Windows por causa de wheels prontas).
  - Windows: durante a instalação marque **"Add Python to PATH"**.
  - macOS: use **Python 3.12** (`brew install python@3.12`). O Python 3.14 quebra a instalação
    do `coincurve` (o build dele exige o `LICENSE` do `cffi` na raiz do `dist-info`, mas o
    `cffi` mais novo guarda em `licenses/`) — veja seção 7.
- Para a análise **Monero**: binário `monero-wallet-rpc` já incluso em
  `bins/monero/{windows,macos,linux}/` (seleção automática por SO).
- Para **OCR de fotos/placas** (opcional): o binário **Tesseract**.
  - macOS: `brew install tesseract`
  - Windows: instalar o Tesseract e garantir que esteja no PATH (ou configurar o caminho).
  - Sem o Tesseract, todo o resto funciona; apenas o modo OCR fica indisponível.
- A leitura de **QR não exige biblioteca nativa** (usa o detector do OpenCV).

## 2. Ambiente e dependências

```bash
# macOS (use o Python 3.12, não o 3.14 — ver seção 1):
/opt/homebrew/bin/python3.12 -m venv venv312
source venv312/bin/activate
# Windows:
# python -m venv .venv
# .venv\Scripts\activate

pip install -r requirements.txt          # produção
# pip install -r requirements-dev.txt     # + dependências de teste
```

## 3. Como executar

```bash
# macOS:
source venv312/bin/activate && python app.py

# Windows:
# .venv\Scripts\activate && python app.py
```

- Abre uma **janela desktop nativa** (WKWebView no macOS, WebView2 no Windows).
- O servidor interno usa uma **porta efêmera de loopback** (não fica exposto à rede).
- Sem `pywebview` instalado, cai para o navegador local automaticamente.

### Modo de desenvolvimento (opcional)
```bash
FENIX_DEBUG=1 python app.py     # liga o reload do Flask; NÃO usar em produção
```
> `FENIX_DEBUG` fica **desligado por padrão** de propósito: o debugger do Flask permitiria
> execução remota de código — inaceitável numa ferramenta forense.

## 4. Rodar os testes

Suítes determinísticas (mesma saída no macOS e no Windows — garantem paridade entre os SOs):

```bash
PYTHONPATH=. .venv/bin/python tests/run_all.py       # macOS/Linux
# set PYTHONPATH=. && .venv\Scripts\python tests\run_all.py   # Windows
```
Cobrem: derivação por chain (vetores canônicos), recuperação avançada e decodificação física.

## 5. Empacotamento (PyInstaller)

O PyInstaller **não faz cross-compile**: gere o executável no mesmo SO de destino.
- macOS: gerar o `.app` no Mac.
- Windows: gerar o `.exe` numa máquina/VM Windows e fazer o smoke test antes de distribuir.
- Incluir `bins/`, `templates/`, `static/` e (se usar OCR) o Tesseract.
- **Assinar o executável** reduz bloqueios de antivírus (o `monero-wallet-rpc` costuma ser
  sinalizado).

## 6. Segurança / higiene forense (importante)

- **Nunca** empacote o arquivo real `api keys.txt` no executável distribuído. Use o modelo
  `api_keys.example.txt`.
- A chave **Etherscan é obrigatória na prática**: a API v2 recusa requisições sem chave, e
  sem ela nenhuma rede EVM é consultada — o app avisa antes de iniciar a varredura e
  novamente ao final, mas o resultado dessas redes sai vazio. Gere uma chave gratuita em
  <https://etherscan.io/apis>. A chave TronGrid é opcional (só afeta limite de taxa).
- Se você já usou chaves de API expostas, **rotacione-as**.
- As carteiras Monero temporárias e caches em `temp_wallets/` são apagados com sobrescrita
  segura ao fim de cada análise.

## 7. Solução de problemas

- **`ModuleNotFoundError`**: rode `pip install -r requirements.txt` no venv ativo.
- **OCR indisponível**: instale o Tesseract (seção 1).
- **Monero travado em "Preparando ambiente"**: verifique se o `monero-wallet-rpc` não está
  bloqueado por antivírus/firewall; teste rodá-lo manualmente.
- **Monero falha com "binário não encontrado" / o arquivo `bins/monero/macos/monero-wallet-rpc`
  some sozinho**: o antivírus está detectando o binário Monero como *coinminer*, matando-o ao
  executar e apagando-o. Confirmado no macOS com **Moonlock/CleanMyMac**. Adicione
  `bins/monero/` à lista de arquivos confiáveis do antivírus e reinstale o binário — passo a
  passo em `bins/monero/README.md`. Isso é ambiente do SO, não bug do app.
- **Janela não abre / erro `Failed to resolve Python.Runtime.Loader.Initialize`**: no
  Windows a janela nativa depende de componentes **do sistema operacional**, que não cabem
  dentro do executável — o .NET Framework (via `pythonnet`/`clr`) e o runtime do WebView2.
  A partir desta versão isso **não derruba mais o programa**: ele avisa no console e segue
  no navegador local, com a análise funcionando igual. Causas comuns, se quiser recuperar a
  janela nativa:
  1. **Arquivos bloqueados pelo Windows** (Mark of the Web) após copiar por zip/rede. Abra
     o PowerShell na pasta do Fênix e rode:
     `Get-ChildItem -Recurse | Unblock-File`
  2. **Execução a partir de unidade de rede mapeada** (ex.: `D:` que é um compartilhamento).
     O .NET recusa carregar assemblies de origem remota — copie a pasta para um disco local.
  3. **.NET Framework antigo**: o `pythonnet` exige **4.7.2+**. Windows 10 1809+ e Windows 11
     já trazem o 4.8; máquinas desatualizadas podem precisar de atualização do Windows.
- **Forçar o modo navegador**: defina `FENIX_NO_GUI=1` antes de abrir o executável. Útil
  quando a janela nativa falha na máquina e você não quer depender do fallback automático.
- **`pip install` falha em `coincurve` com "Expected exactly one LICENSE file in cffi
  distribution, got 0"** (típico no macOS com Python 3.14): recrie o venv com Python 3.12
  (`brew install python@3.12`), que tem wheels prontas para `coincurve` e evita o build a
  partir do código-fonte.

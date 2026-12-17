<p align="center">
  <img src="static/img/logo.png" alt="Fênix" width="140">
</p>

<h1 align="center">Fênix</h1>
<p align="center"><strong>Apoio em Recuperação de Ativos Virtuais</strong></p>

<p align="center">
  <a href="https://github.com/VytautasZumas/Fenix/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/VytautasZumas/Fenix?label=vers%C3%A3o"></a>
  <img alt="Windows" src="https://img.shields.io/badge/Windows-execut%C3%A1vel-0078D6">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB">
</p>

Ferramenta gratuita desenvolvida para apoiar investigações envolvendo criptoativos. A Fênix surgiu das dificuldades enfrentadas por profissionais ao se depararem com uma seed de recuperação e a necessidade de derivar endereços em profundidade suficiente para localizar saldos ocultos em carteiras de ativos virtuais.

A partir de uma seed apreendida (frase de 12/24 palavras, placa metálica, QR ou anotação parcial), a Fênix deriva os endereços das principais redes, consulta saldos, tokens, NFTs e histórico, e ajuda a reconstruir seeds incompletas ou com erro.

![Buscar Ativos](docs/img/01-buscar-ativos.png)

## Sumário

- [Funcionalidades](#funcionalidades)
- [Uso rápido (Windows)](#uso-rápido-windows)
- [Chaves de API](#chaves-de-api)
- [Telas](#telas)
- [Rodar a partir do código-fonte](#rodar-a-partir-do-código-fonte)
- [Solução de problemas](#solução-de-problemas)
- [Segurança e uso responsável](#segurança-e-uso-responsável)

## Funcionalidades

| Ferramenta | O que faz |
|---|---|
| **Buscar Ativos** | Deriva endereços a partir de uma seed BIP39 ou Electrum (com passphrase opcional) e verifica saldo, tokens, NFTs e histórico. Detecta o tipo da seed e sugere os caminhos de derivação das carteiras mais comuns, ou da carteira usada pelo investigado. Exporta CSV. |
| **Recuperar Seed** | Reconstrói seeds com palavra faltante, erro de digitação ou OCR, palavras fora de ordem, casos mistos e passphrase. Um endereço-alvo opcional descarta as candidatas erradas. |
| **Identificar Seed** | Descobre se a frase é BIP39, Electrum, Monero, SLIP39 (Shamir), Aezeed (Lightning), Algorand, TON e outros. Também reconhece chaves (xprv, WIF, hex). Funciona offline. |
| **Decodificar QR** | Lê QR codes e fotos de seeds (com OCR opcional) e devolve a frase para a busca. |
| **Placa 1248** | Converte placas metálicas no padrão 1248 (e placas de prefixo de 4 letras) em palavras BIP39. |
| **Monero (XMR)** | Analisa seeds Monero de 16 ou 25 palavras com janela de datas/blocos, usando o `monero-wallet-rpc` embutido. |

**Redes consultadas:** Bitcoin (P2PKH, P2SH, Bech32, Taproot), Ethereum, BNB Smart Chain, Polygon, Base, Optimism, Arbitrum, Avalanche, Gnosis, Linea, Scroll, Blast, TRON, Solana, Litecoin, Dogecoin, Dash, Bitcoin Cash, Zcash e Monero.

**Interface:** tema claro ou escuro, português ou inglês, avisos claros quando alguma consulta falha (uma consulta que falhou nunca aparece como "carteira vazia").

## Uso rápido (Windows)

1. Abra a página [**Releases**](https://github.com/VytautasZumas/Fenix/releases/latest) e baixe o arquivo `.zip` da versão mais recente (atualmente **Fenix v7.0-beta**).
2. Descompacte o `.zip` **mantendo a estrutura de pastas** (o `Fenix.exe` precisa ficar ao lado da pasta `_internal`).
3. Execute `Fenix.exe`. A Fênix abre numa janela própria. Se a janela não abrir, ela usa o navegador automaticamente.
4. Informe as [chaves de API](#chaves-de-api) e comece a busca.

> O antivírus pode bloquear o `monero-wallet-rpc` (usado só na análise Monero). Veja [Solução de problemas](#solução-de-problemas).

## Chaves de API

As chaves são gratuitas e permitem que a Fênix consulte os endereços gerados nas blockchains. Elas ficam só no seu computador: são enviadas apenas aos serviços de consulta correspondentes e não são gravadas pelo programa.

| Chave | Para quê | Necessária? | Onde gerar |
|---|---|---|---|
| **Etherscan** (`ethereum`) | Redes EVM (Ethereum, Polygon, Arbitrum e demais) | **Sim**, na prática | [etherscan.io/apidashboard](https://etherscan.io/apidashboard) |
| **TronGrid** (`tron`) | Saldo e histórico TRON | Recomendada (sem ela os limites são bem menores) | [trongrid.io/dashboard/keys](https://www.trongrid.io/dashboard/keys) |
| **TronScan** (`tronscan`) | Lista completa de tokens TRC-20 | Opcional | [tronscan.org](https://tronscan.org/) (menu da conta > API Keys) |

Bitcoin, Solana, Litecoin, Dogecoin, Dash, Bitcoin Cash, Zcash e Monero não precisam de chave.

### Como obter a chave da Etherscan

1. Crie uma conta gratuita em [etherscan.io/register](https://etherscan.io/register) e confirme o e-mail.
2. Acesse [etherscan.io/apidashboard](https://etherscan.io/apidashboard) e clique em **Add** para criar uma chave.
3. Copie o **API Key Token** gerado.

<img width="1308" alt="Painel de chaves da Etherscan" src="https://github.com/user-attachments/assets/fd8bb074-b0f1-43d8-93de-16d1f49c9063" />

> **Plano gratuito da Etherscan:** desde 2025 o plano grátis não cobre BSC, Base, Optimism, Avalanche, Gnosis, Scroll e Blast, e limita o uso a 3 consultas por segundo. Nessas redes a Fênix passa automaticamente para fontes gratuitas alternativas (Blockscout, Routescan e nós públicos) e avisa, no resultado, o que não pôde ser verificado. Para cobertura completa dessas redes é preciso um plano pago da Etherscan. A Blast ainda não tem fonte gratuita alternativa.

### Como obter a chave da TronGrid

1. Crie uma conta em [trongrid.io](https://www.trongrid.io/) e entre no painel.
2. Em [Dashboard > API Keys](https://www.trongrid.io/dashboard/keys), clique em **Create API Key** e dê um nome a ela.
3. Copie a chave gerada.

<img width="1434" alt="Painel de chaves da TronGrid" src="https://github.com/user-attachments/assets/2bd78b63-0d7c-4ac8-82c9-c2db0cfb983f" />

### Como informar as chaves na Fênix

Você pode digitar cada chave no seu campo, na seção de chaves da tela **Buscar Ativos**, ou carregar tudo de uma vez com o botão **Selecionar Arquivo**, usando um `.txt` neste formato (modelo em [`api_keys.example.txt`](api_keys.example.txt)):

```text
ethereum=SUA_CHAVE_ETHERSCAN
tron=SUA_CHAVE_TRONGRID
tronscan=SUA_CHAVE_TRONSCAN
```

Linhas começando com `#` são ignoradas. Guarde esse arquivo em local seguro e **nunca** o publique ou envie junto com o executável.

## Telas

<table>
  <tr>
    <td width="50%"><img src="docs/img/02-recuperar-seed.png" alt="Recuperar Seed"><br><sub><b>Recuperar Seed:</b> palavra faltante, erro de OCR, ordem trocada, misto e passphrase.</sub></td>
    <td width="50%"><img src="docs/img/03-identificar-seed.png" alt="Identificar Seed"><br><sub><b>Identificar Seed:</b> descobre o padrão da frase ou da chave, offline.</sub></td>
  </tr>
  <tr>
    <td><img src="docs/img/04-decodificar-qr.png" alt="Decodificar QR"><br><sub><b>Decodificar QR:</b> lê QR codes e fotos de seeds.</sub></td>
    <td><img src="docs/img/05-placa-1248.png" alt="Placa 1248"><br><sub><b>Placa 1248:</b> converte placas metálicas em palavras BIP39.</sub></td>
  </tr>
  <tr>
    <td><img src="docs/img/06-monero.png" alt="Monero"><br><sub><b>Monero (XMR):</b> análise de seeds de 16 ou 25 palavras.</sub></td>
    <td><img src="docs/img/07-modo-escuro.png" alt="Modo escuro"><br><sub><b>Modo escuro</b>, alternado no canto superior direito.</sub></td>
  </tr>
</table>

## Rodar a partir do código-fonte

Requer **Python 3.11 ou mais novo** (no Windows, marque *Add Python to PATH* na instalação).

```powershell
git clone https://github.com/VytautasZumas/Fenix.git
cd Fenix
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

No macOS ou Linux, troque a ativação por `source .venv/bin/activate` (no macOS use o Python 3.12; veja o [DEPLOY.md](DEPLOY.md)).

- Para abrir no navegador em vez da janela própria, defina `FENIX_NO_GUI=1` antes de rodar. Para fixar a porta, use `FENIX_PORT=7654`.
- Os binários do `monero-wallet-rpc` não ficam no código-fonte. Para usar a análise Monero a partir do código, baixe-os conforme [`bins/monero/README.md`](bins/monero/README.md).
- O OCR de fotos é opcional e exige o [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) instalado.
- Testes: `python tests/run_all.py`. Empacotamento do `.exe` com PyInstaller: veja o [DEPLOY.md](DEPLOY.md).

## Solução de problemas

| Situação | O que fazer |
|---|---|
| Aviso "Consultas que falharam" | A consulta daquela rede não aconteceu ou ficou incompleta: o resultado dela **não** significa carteira vazia. Confira a chave de API e tente de novo mais tarde. |
| `Missing/Invalid API Key` | A chave da Etherscan está ausente ou errada. Gere uma nova no painel e cole de novo. |
| `Free API access is not supported for this chain` | A rede não está no plano grátis da Etherscan. A Fênix usa fontes alternativas automaticamente e informa o que não verificou. |
| Rate limit ou timeout | Muitas consultas seguidas ou servidor lento. A Fênix repete a consulta sozinha. Se persistir, reduza a faixa de índices e tente de novo. |
| Antivírus apagou o `monero-wallet-rpc` | Adicione a pasta da Fênix às exceções do antivírus e descompacte o `.zip` de novo. Detalhes em [`bins/monero/README.md`](bins/monero/README.md). |
| A janela não abre | A Fênix usa o navegador automaticamente. O endereço local aparece no terminal. |

## Segurança e uso responsável

- **Uso restrito a investigações autorizadas.** As chaves privadas derivadas aparecem na tela e podem ser exportadas: use apenas com seeds sob custódia legal e num computador seguro.
- A Fênix roda localmente. O servidor interno escuta só no próprio computador (`127.0.0.1`), em porta aleatória.
- As consultas às blockchains revelam os endereços pesquisados aos serviços de consulta (Etherscan, TronGrid, Blockstream e outros). Identificar uma seed não exige internet.

---

[Guia Fênix (PDF)](https://github.com/user-attachments/files/23291499/Guia.Fenix.pdf)

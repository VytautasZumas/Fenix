# Monero Binaries Directory

Este diretório contém os binários oficiais do Monero Wallet RPC usados pela Fenix para derivação e verificação de saldos de carteiras Monero.

## ⚠️ ANTIVÍRUS APAGA ESTE BINÁRIO (importante)

Os binários Monero (`monero-wallet-rpc`, `monerod`) contêm um minerador de CPU e por
isso são frequentemente detectados por antivírus como "coinminer"/"bitminer". No macOS,
o **Moonlock/CleanMyMac** (e no Windows o Defender/antivírus corporativo) **mata o
processo ao iniciá-lo (SIGKILL) e apaga o arquivo do disco** — deixando o app com o erro
"binário não encontrado".

**Correção:** adicione a pasta `bins/monero/` (ou o próprio `monero-wallet-rpc`) à
**lista de arquivos confiáveis / exclusões** do antivírus. Depois reinstale o binário
(o antivírus provavelmente já o apagou). No Moonlock a exclusão vale por caminho, então
mantenha o binário sempre em `bins/monero/macos/monero-wallet-rpc`.

### Reinstalar no macOS (Apple Silicon / arm64):
```bash
curl -L -o /tmp/monero.tar.bz2 https://downloads.getmonero.org/cli/macarm8
tar xjf /tmp/monero.tar.bz2 -C /tmp
cp /tmp/monero-*/monero-wallet-rpc bins/monero/macos/monero-wallet-rpc
chmod +x bins/monero/macos/monero-wallet-rpc
bins/monero/macos/monero-wallet-rpc --version   # deve imprimir a versão sem ser morto
```
Se o comando acima for morto ("Killed: 9") ou o arquivo sumir, a exclusão no antivírus
ainda não está ativa.

## Versão: v0.18.5.1 (Fluorine Fermi) — macOS arm64
## Versão empacotada anterior: v0.18.3.4 (Oxygen Orion)

### Estrutura:
```
bins/monero/
├── windows/
│   └── monero-wallet-rpc.exe
├── macos/
│   └── monero-wallet-rpc
└── linux/
    └── monero-wallet-rpc
```

> **No repositório GitHub** as subpastas `windows/`, `macos/` e `linux/` não são versionadas
> (binários de 30–40 MB). O executável da página Releases já os traz embutidos. Para rodar
> a partir do código-fonte, baixe o Monero CLI no link abaixo e coloque o
> `monero-wallet-rpc` na subpasta do seu sistema, conforme a estrutura acima.

## Download Oficial:
https://www.getmonero.org/downloads/

## Checksums (SHA256):
Verificar após download via:
```bash
shasum -a 256 monero-wallet-rpc*
```

## Licença:
Os binários Monero são distribuídos sob BSD 3-Clause License.
Código fonte: https://github.com/monero-project/monero

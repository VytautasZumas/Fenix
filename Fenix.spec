# -*- mode: python ; coding: utf-8 -*-
# Build: .venv\Scripts\pyinstaller Fenix.spec --noconfirm
# Gera dist\Fenix\Fenix.exe (onedir). Rodar o smoke test antes de distribuir.
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = []
binaries = []
hiddenimports = []

# Pacotes com dados embutidos e/ou extensões nativas que o analisador estático
# do PyInstaller não coleta sozinho por completo.
for pkg in [
    'bip_utils', 'monero', 'polyseed', 'shamir_mnemonic',
    'pyzbar', 'coincurve', 'cbor2', 'nacl', 'ed25519_blake2b',
    'cv2', 'webview', 'clr_loader', 'pythonnet',
]:
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

# Módulos de utils/ importados tardiamente (dentro de funções) no app.py —
# o modulegraph às vezes não os segue, então listamos explicitamente.
hiddenimports += collect_submodules('utils')
hiddenimports += ['clr']

# Recursos da aplicação. bins/ é resolvido em runtime por
# utils/monero_rpc.py via Path(__file__).parent.parent/"bins".
datas += [
    ('templates', 'templates'),
    ('static', 'static'),
    ('bins', 'bins'),
]


a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Fenix',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    # console=True: mantém o terminal visível para ver tracebacks durante o teste.
    # Para a versão de distribuição final, trocar para console=False.
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Fenix',
)

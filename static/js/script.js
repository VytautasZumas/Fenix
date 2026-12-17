// Variável global para armazenar todos os endereços derivados
// Variável global para armazenar todos os endereços derivados (apenas com saldo/histórico)
let allDerivedWalletsData = [];
// Nova variável para armazenar ABSOLUTAMENTE TODOS os endereços gerados (para o CSV completo)
let fullDerivedWalletsList = [];
// Lock para prevenir múltiplos cliques
let isSearching = false;
// Busca em andamento: id enviado ao servidor + AbortController para cortar o stream.
let currentSearch = null;

function _newSearchId() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

async function cancelSearch() {
    if (!currentSearch || currentSearch.cancelled) return;
    currentSearch.cancelled = true;
    const btn = document.getElementById('cancelSearchButton');
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner"></span> ${getText('btn.cancelling')}`;
    }
    // 1) avisa o servidor para parar a varredura; 2) corta o stream no navegador.
    try {
        await fetch('/cancel_search', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ search_id: currentSearch.id })
        });
    } catch (e) { console.warn('Falha ao avisar cancelamento ao servidor:', e); }
    currentSearch.controller.abort();
}

// --- i18n Logic ---
let currentLanguage = localStorage.getItem('appLang') || 'pt';

function getText(key, replacements = {}) {
    const lang = currentLanguage;
    let text = translations[lang][key] || key;

    for (const [placeholder, value] of Object.entries(replacements)) {
        text = text.replace(`{${placeholder}}`, value);
    }
    return text;
}

function updateInterface() {
    document.querySelectorAll('[data-i18n]').forEach(el => {
        const key = el.getAttribute('data-i18n');
        const text = getText(key);

        if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') {
            if (el.getAttribute('placeholder')) {
                el.placeholder = text;
            }
        } else {
            // Preserve child elements (like icons) if they exist and we only want to change text?
            // Actually, for simplicity, most elements just have text. 
            // If they have icons, we might need to be careful.
            // Let's check if there are conflicting elements. 
            // Usually simpler to just replace textContent, but if there's an icon, it gets wiped.
            // Check index.html: most headers and labels are text-only or have icon OUTSIDE the element targeting i18n.
            // Exception: buttons like "Buscar Ativos" have span structure.
            // Update: I customized index.html to put data-i18n on the SPAN inside the button, not the button itself.
            el.textContent = text;
        }
    });

    // Tooltips traduzíveis (ex.: switch de tema).
    document.querySelectorAll('[data-i18n-title]').forEach(el => {
        el.title = getText(el.getAttribute('data-i18n-title'));
    });

    const btn = document.getElementById('langToggle');
    if (btn) btn.textContent = currentLanguage === 'pt' ? 'EN' : 'PT';

    // Update specific dynamic placeholders if needed
    // e.g., the unknown position label text which changes dynamically? 
    // Handled in specific functions.
}

function toggleLanguage() {
    currentLanguage = currentLanguage === 'pt' ? 'en' : 'pt';
    localStorage.setItem('appLang', currentLanguage);
    updateInterface();
}

// --- Tema claro/escuro ---
function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    try { localStorage.setItem('appTheme', theme); } catch (e) { }
    const toggle = document.getElementById('themeToggle');
    if (toggle) toggle.checked = (theme === 'dark');
}

function toggleTheme(isDark) {
    applyTheme(isDark ? 'dark' : 'light');
}


// Função para exibir erros de forma centralizada
function showError(message, isSuccess = false) {
    const errorElement = document.getElementById('errorMessage');
    errorElement.textContent = message;
    errorElement.style.display = 'block';

    if (isSuccess) {
        errorElement.style.backgroundColor = 'rgba(0, 184, 148, 0.1)';
        errorElement.style.color = 'var(--success-color)';
        errorElement.style.borderColor = 'var(--success-color)';
    } else {
        errorElement.style.backgroundColor = 'rgba(255, 118, 117, 0.1)';
        errorElement.style.color = 'var(--error-color)';
        errorElement.style.borderColor = 'var(--error-color)';
    }

    const resultsArea = document.querySelector('.results-area');
    if (resultsArea) resultsArea.style.display = 'block';

    setTimeout(() => {
        errorElement.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }, 100);
}

// --- AVISOS DE CONSULTA (não fatais) ---
// Redes que dependem da Etherscan (uma chave só, via parâmetro chainid).
const EVM_NETWORKS = ['ETH', 'BSC', 'MATIC', 'BASE', 'OPTIMISM', 'ARBITRUM',
                      'AVAX', 'GNOSIS', 'LINEA', 'SCROLL', 'BLAST'];

let collectedWarnings = [];

function resetWarnings() {
    collectedWarnings = [];
    const el = document.getElementById('warningMessage');
    if (el) { el.innerHTML = ''; el.style.display = 'none'; }
}

// Consulta que falhou não pode passar despercebida: sem isso o perito lê a tabela
// vazia como "carteira limpa" quando na verdade a busca não chegou a acontecer.
function showWarning(message) {
    if (collectedWarnings.includes(message)) return;
    collectedWarnings.push(message);

    const el = document.getElementById('warningMessage');
    if (!el) return;
    el.innerHTML = `<strong>${getText('msg.query_failed_title')}</strong><ul>` +
        collectedWarnings.map(m => `<li>${m}</li>`).join('') + '</ul>';
    el.style.display = 'block';

    const resultsArea = document.querySelector('.results-area');
    if (resultsArea) resultsArea.style.display = 'block';
}

// Bloqueio temporário: sem chave Etherscan a consulta EVM não retorna nada e o
// resultado sairia "vazio" para toda rede EVM. O usuário decide se segue assim.
function confirmMissingEvmKey(selectedNetworks, ethereumKey) {
    const evmSelecionadas = selectedNetworks.filter(n => EVM_NETWORKS.includes(n));
    if (evmSelecionadas.length === 0 || ethereumKey) return true;
    return confirm(getText('msg.no_evm_key_confirm', { networks: evmSelecionadas.join(', ') }));
}

// --- LÓGICA PRINCIPAL DE BUSCA ---
// --- LÓGICA PRINCIPAL DE BUSCA COM PROGRESSO REAL ---
async function searchAddresses() {
    if (isSearching) return; // Bloqueia se já estiver rodando

    // Desabilita botão IMEDIATAMENTE antes de qualquer validação
    const searchButton = document.getElementById('searchButton');
    searchButton.disabled = true;
    isSearching = true;

    // Função auxiliar para resetar o estado em caso de erro prematuro
    const resetState = () => {
        isSearching = false;
        searchButton.disabled = false;
        searchButton.innerHTML = `<span class="btn-icon"><i class="ph ph-magnifying-glass"></i></span> ${getText('btn.search')}`;
    };

    const seedPhrase = document.getElementById('seedPhrase').value.trim();
    if (!seedPhrase) {
        showError(getText('msg.insert_seed'));
        resetState();
        return;
    }

    const selectedNetworks = Array.from(document.querySelectorAll('input[name="network"]:checked'))
        .map(checkbox => checkbox.value);

    if (selectedNetworks.length === 0) {
        showError(getText('msg.select_network'));
        resetState();
        return;
    }

    let btcAddressTypes = [];
    if (document.getElementById('btcCheckbox').checked) {
        btcAddressTypes = Array.from(document.querySelectorAll('input[name="btcAddressType"]:checked'))
            .map(checkbox => checkbox.value);
        if (btcAddressTypes.length === 0) {
            showError(getText('msg.select_btc_type'));
            resetState();
            return;
        }
    }

    const accountRange = document.getElementById('accountRange').value;
    const indexRange = document.getElementById('indexRange').value;
    const changeTypes = Array.from(document.querySelectorAll('input[name="changeType"]:checked')).map(cb => parseInt(cb.value));
    if (changeTypes.length === 0) {
        showError(getText('msg.select_change'));
        resetState();
        return;
    }

    const usePassphrase = document.getElementById('usePassphrase').checked;
    const passphrase = usePassphrase ? document.getElementById('passphrase').value : '';

    const apiKeys = {
        ethereum: document.getElementById('apiKeyEthereum')?.value.trim() ?? '',
        tron: document.getElementById('apiKeyTron')?.value.trim() ?? '',
        tronscan: document.getElementById('apiKeyTronscan')?.value.trim() ?? ''
    };

    if (!confirmMissingEvmKey(selectedNetworks, apiKeys.ethereum)) {
        resetState();
        return;
    }

    // UI Reset
    resetWarnings();
    document.querySelector('.results-area').style.display = 'block';
    document.getElementById('errorMessage').style.display = 'none';
    const resultsTableBody = document.getElementById('resultsTable').querySelector('tbody');
    resultsTableBody.innerHTML = '';
    document.getElementById('totalUsdValue').textContent = '$0.00';
    document.getElementById('foundCount').textContent = '0';
    allDerivedWalletsData = [];
    fullDerivedWalletsList = [];

    // Progress Bar Reset
    const progressContainer = document.getElementById('progressContainer');
    const progressBarFill = document.getElementById('progressBarFill');
    const progressStatusText = document.getElementById('progressStatusText');
    const progressPercent = document.getElementById('progressPercent');

    progressContainer.style.display = 'block';
    progressBarFill.style.width = '0%';
    progressPercent.textContent = '0%';
    progressStatusText.textContent = getText('text.initializing');

    // Texto do botão já foi atualizado? Se não, atualiza agora
    searchButton.innerHTML = `<span class="spinner"></span> ${getText('btn.searching')}`;

    currentSearch = { id: _newSearchId(), controller: new AbortController(), cancelled: false,
                      current: 0, total: 0 };
    const cancelButton = document.getElementById('cancelSearchButton');
    if (cancelButton) {
        cancelButton.disabled = false;
        cancelButton.innerHTML = `<span class="btn-icon"><i class="ph ph-x-circle"></i></span> ${getText('btn.cancel_search')}`;
        cancelButton.style.display = 'inline-flex';
    }

    let totalUsdSum = 0;
    let foundCount = 0;
    // Set para rastrear duplicatas locais rapidamente (Address + Network)
    const processedWallets = new Set();

    try {
        const response = await fetch('/derive_and_check', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            signal: currentSearch.controller.signal,
            body: JSON.stringify({
                seed_phrase: seedPhrase, passphrase, selected_networks: selectedNetworks,
                account_indices: accountRange, address_indices: indexRange,
                bitcoin_address_types: btcAddressTypes, api_keys: apiKeys,
                change_types: changeTypes, search_id: currentSearch.id,
                custom_paths: currentCustomPaths(selectedNetworks)
            })
        });

        if (!response.ok) {
            const errData = await response.json();
            throw new Error(errData.error || getText('msg.request_error'));
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let buffer = "";

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;

            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split("\n");

            // Processa todas as linhas completas
            buffer = lines.pop();

            for (const line of lines) {
                if (!line.trim()) continue;
                try {
                    const msg = JSON.parse(line);

                    if (msg.type === 'start') {
                        currentSearch.total = msg.total;
                        progressStatusText.textContent = getText('msg.total_addresses', { total: msg.total });
                    }
                    else if (msg.type === 'all_derived_wallets') {
                        // Captura a lista completa enviada pelo backend
                        fullDerivedWalletsList = msg.data;
                    }
                    else if (msg.type === 'progress') {
                        // "current" é o endereço em consulta; concluídos = current - 1
                        currentSearch.current = Math.max(0, msg.current - 1);
                        currentSearch.total = msg.total;
                        const pct = Math.round((msg.current / msg.total) * 100);
                        progressBarFill.style.width = `${pct}%`;
                        progressPercent.textContent = `${pct}%`;
                        progressStatusText.textContent = msg.message;
                    }
                    else if (msg.type === 'found') {
                        const item = msg.data;
                        const uniqueKey = `${item.address}_${item.network}`;

                        // Verifica se já processamos este endereço para evitar duplicidade na tabela
                        if (!processedWallets.has(uniqueKey)) {
                            processedWallets.add(uniqueKey);

                            foundCount++;
                            document.getElementById('foundCount').textContent = foundCount;

                            // Atualiza saldo total
                            const balanceUsd = parseFloat(item.balance_usd);
                            if (!isNaN(balanceUsd)) totalUsdSum += balanceUsd;
                            document.getElementById('totalUsdValue').textContent = `$${totalUsdSum.toFixed(2)}`;

                            // Adiciona ao array global e tabela
                            allDerivedWalletsData.push(item);
                            addResultRow(item, resultsTableBody);
                        }
                    }
                    else if (msg.type === 'warning') {
                        // Erro de rede inteira já vem prefixado ("ETH: ..."); erro de um
                        // token isolado não vem — só aí o prefixo é acrescentado.
                        const rede = msg.network || '';
                        const texto = msg.message.startsWith(`${rede}:`)
                            ? msg.message
                            : `${rede}: ${msg.message}`.trim();
                        showWarning(texto);
                    }
                    else if (msg.type === 'cancelled') {
                        currentSearch.cancelled = true;
                        currentSearch.current = msg.current;
                    }
                    else if (msg.type === 'completed') {
                        progressStatusText.textContent = getText('msg.search_complete');
                        progressBarFill.style.width = '100%';
                        progressPercent.textContent = '100%';
                    }
                    else if (msg.type === 'error') {
                        throw new Error(msg.message);
                    }

                } catch (e) {
                    console.error("Erro ao processar linha JSON:", e);
                }
            }
        }

        if (allDerivedWalletsData.length === 0) {
            const row = resultsTableBody.insertRow();
            const cell = row.insertCell();
            cell.colSpan = 7;
            cell.colSpan = 7;
            cell.textContent = getText('msg.no_results');
            cell.style.textAlign = 'center';
            cell.className = 'indicator-vazio'; // Aplica estilo vazio
        }

    } catch (error) {
        if (!(currentSearch && currentSearch.cancelled && error.name === 'AbortError')) {
            console.error('Erro na requisição:', error);
            showError(`${getText('msg.error_prefix')}${error.message}`);
        }
    } finally {
        if (currentSearch && currentSearch.cancelled) {
            progressStatusText.textContent = getText('msg.search_cancelled',
                { current: currentSearch.current, total: currentSearch.total });
        }
        const cancelBtn = document.getElementById('cancelSearchButton');
        if (cancelBtn) cancelBtn.style.display = 'none';
        currentSearch = null;
        searchButton.disabled = false;
        searchButton.innerHTML = `<span class="btn-icon"><i class="ph ph-magnifying-glass"></i></span> ${getText('btn.search')}`;
        isSearching = false; // Libera o lock
        // Delay para esconder a barra se desejar, ou mantém visível como "Concluído"
    }
}

// --- Formatação de valores/ativos ---
function formatAmt(n) {
    n = Number(n);
    if (!isFinite(n) || n === 0) return '0';
    if (n >= 1000) return n.toLocaleString('en-US', { maximumFractionDigits: 2 });
    if (n >= 1) return n.toLocaleString('en-US', { maximumFractionDigits: 4 });
    return n.toLocaleString('en-US', { maximumFractionDigits: 8 });
}

function _chip(text, kind, title) {
    const s = document.createElement('span');
    s.className = `asset-chip chip-${kind}`;
    s.textContent = text;
    if (title) s.title = title;
    return s;
}

// Monta a célula de ativos: chip do saldo nativo + chips de tokens + badge de NFTs.
function buildAssetCell(item) {
    const wrap = document.createElement('div');
    wrap.className = 'asset-cell';
    const nativeNum = parseFloat(item.balance_native || 0);
    const tokens = item.balances_tokens || [];
    const nfts = item.nfts || [];

    if (item.has_real_balance) {
        if (item.network === 'BTC' && item.balance_satoshi && Number(item.balance_satoshi) > 0) {
            wrap.appendChild(_chip(`${formatAmt(nativeNum)} BTC`, 'native'));
        } else if (nativeNum > 0) {
            wrap.appendChild(_chip(`${formatAmt(nativeNum)} ${item.network}`, 'native'));
        }
        tokens.forEach(t => {
            const usd = (t.usd != null) ? ` ($${Number(t.usd).toLocaleString('en-US', { maximumFractionDigits: 2 })})` : '';
            wrap.appendChild(_chip(`${formatAmt(t.amount)} ${t.symbol}`, 'token',
                `${t.symbol}${t.contract ? ' · ' + t.contract : ''}${usd}`));
        });
        if (nfts.length) {
            const total = nfts.reduce((s, n) => s + (Number(n.count) || 0), 0);
            const names = nfts.map(n => `${n.collection} ×${n.count} (${n.standard})`).join('\n');
            wrap.appendChild(_chip(`${total} NFT${total > 1 ? 's' : ''} · ${nfts.length} col.`, 'nft', names));
        }
        if (!wrap.children.length) wrap.appendChild(document.createTextNode('0.00'));
    } else if (item.has_transactions) {
        const s = document.createElement('span');
        s.textContent = getText('status.with_history');
        s.className = 'indicator-historico';
        wrap.appendChild(s);
    } else {
        const s = document.createElement('span');
        s.textContent = getText('status.empty');
        s.className = 'indicator-vazio';
        wrap.appendChild(s);
    }
    return wrap;
}

// Nova função auxiliar para adicionar linha única
function addResultRow(item, tbody) {
    const row = tbody.insertRow();

    row.insertCell(0).textContent = item.address;
    row.insertCell(1).textContent = item.network;

    const balanceUsdNum = parseFloat(item.balance_usd || 0);

    const balanceCell = row.insertCell(2);
    balanceCell.className = 'status-col ' +
        (item.has_real_balance ? 'indicator-saldo' : item.has_transactions ? 'indicator-historico' : 'indicator-vazio');
    balanceCell.appendChild(buildAssetCell(item));

    const usdCell = row.insertCell(3);
    usdCell.textContent = !isNaN(balanceUsdNum) && balanceUsdNum > 0 ? `$${balanceUsdNum.toFixed(2)}` : '-';

    row.insertCell(4).textContent = item.derivation_path + (item.wallet ? ` (${item.wallet})` : '');

    const pkCell = row.insertCell(5);
    pkCell.className = 'private-key-cell';
    const pkTextSpan = document.createElement('span');
    pkTextSpan.textContent = item.private_key;
    const copyButton = document.createElement('button');
    copyButton.innerHTML = '<i class="ph ph-copy"></i>';
    copyButton.title = 'Copiar chave privada';
    copyButton.className = 'copy-btn';
    copyButton.onclick = () => copyToClipboard(item.private_key, copyButton);
    pkCell.append(pkTextSpan, copyButton);

    const explorerCell = row.insertCell(6);
    const explorerLink = document.createElement('a');
    explorerLink.href = item.explorer_link;
    explorerLink.target = '_blank';
    explorerLink.innerHTML = '<i class="ph ph-arrow-square-out"></i>';
    explorerLink.title = 'Ver no explorador';
    explorerCell.appendChild(explorerLink);
}

// Mantida para compatibilidade se algo chamar displayResults antigo (opcional)
function displayResults(results) { /* Deprecated by streaming logic */ }

// --- FUNÇÕES DE UTILIDADE ---
async function copyToClipboard(text, buttonElement) {
    try {
        await navigator.clipboard.writeText(text);
        buttonElement.innerHTML = '<i class="ph ph-check"></i>';
        setTimeout(() => { buttonElement.innerHTML = '<i class="ph ph-copy"></i>'; }, 2000);
    } catch (err) {
        console.error('Falha ao copiar:', err);
        showError(getText('msg.copy_error'));
    }
}

function exportResults(format) {
    if (format !== 'csv') return showError(getText('msg.format_not_supported', { format: format.toUpperCase() }));
    const headers = Array.from(document.querySelectorAll('#resultsTable thead th')).map(th => `"${th.textContent.trim()}"`);
    const rows = Array.from(document.querySelectorAll('#resultsTable tbody tr'));

    if (rows.length === 0 || (rows.length === 1 && rows[0].cells.length < headers.length)) {
        return showError(getText('msg.no_visible_results'));
    }
    let csvContent = "\ufeff" + headers.join(',') + '\n';
    rows.forEach(row => {
        const rowData = Array.from(row.querySelectorAll('td')).map((cell, index) => {
            let text = '';
            if (cell.classList.contains('private-key-cell')) {
                text = cell.querySelector('span')?.textContent ?? '';
            } else if (index === 6) {
                text = cell.querySelector('a')?.href ?? '';
            } else {
                const assetCell = cell.querySelector('.asset-cell');
                if (assetCell) {
                    // Junta os chips de ativos com separador legível no CSV.
                    const chips = Array.from(assetCell.querySelectorAll('.asset-chip')).map(c => c.textContent.trim());
                    text = chips.length ? chips.join(' | ') : assetCell.textContent.trim();
                } else {
                    text = cell.textContent;
                }
            }
            return `"${text.replace(/"/g, '""')}"`;
        });
        csvContent += rowData.join(',') + '\n';
    });
    downloadCsv(csvContent, 'fenix_resultados_visiveis.csv');
}

function exportAllResultsToCsv() {
    if (fullDerivedWalletsList.length === 0) {
        return showError(getText('msg.no_derived_wallets'));
    }
    const headers = ["Endereço", "Rede", "Caminho Derivação", "Chave Privada", "Tipo de Endereço"];
    let csvContent = "\ufeff" + headers.map(h => `"${h}"`).join(',') + '\n';

    // Usa a lista COMPLETA (fullDerivedWalletsList) em vez da filtrada (allDerivedWalletsData)
    fullDerivedWalletsList.forEach(item => {
        const rowData = [
            item.address, item.network, item.derivation_path,
            item.private_key, item.address_type || 'N/A'
        ].map(data => `"${String(data).replace(/"/g, '""')}"`);
        csvContent += rowData.join(',') + '\n';
    });
    downloadCsv(csvContent, 'fenix_todos_enderecos.csv');
}

// Salva um export na pasta Downloads via backend. No app desktop (pywebview/WKWebView),
// baixar por Blob/`<a download>` faz a janela NAVEGAR para o conteúdo e substituir o
// painel; por isso gravamos pelo servidor (fetch, sem navegação). O fallback por Blob só
// entra quando rodando num navegador comum, onde o download normal funciona.
async function saveExportToDownloads(content, fileName, mime, onDone) {
    try {
        const resp = await fetch('/save_export', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: fileName, content })
        });
        const data = await resp.json();
        if (!resp.ok || !data.success) throw new Error(data.error || 'save failed');
        if (onDone) onDone(true, data.path);
    } catch (err) {
        try {
            const blob = new Blob([content], { type: mime || 'application/octet-stream' });
            const link = document.createElement('a');
            link.href = URL.createObjectURL(blob);
            link.download = fileName;
            link.style.display = 'none';
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
            setTimeout(() => URL.revokeObjectURL(link.href), 1000);
            if (onDone) onDone(true, fileName);
        } catch (err2) {
            if (onDone) onDone(false, err.message);
        }
    }
}

function downloadCsv(content, fileName) {
    saveExportToDownloads(content, fileName, 'text/csv;charset=utf-8;', (ok, info) => {
        if (ok) showError(getText('msg.file_saved', { path: info }), true);
        else showError(getText('msg.error_prefix') + info);
    });
}

function uploadApiKeys(file) {
    if (!file) {
        document.getElementById('fileName').textContent = 'Nenhum arquivo selecionado.';
        return;
    }
    document.getElementById('fileName').textContent = file.name;

    const reader = new FileReader();
    reader.onload = (e) => {
        const lines = e.target.result.split(/\r?\n/);
        let keysLoadedCount = 0;
        lines.forEach(line => {
            // Divide só no 1º "=" (a chave pode conter "="); ignora linhas de comentário.
            const sep = line.indexOf('=');
            if (sep < 0 || line.trim().startsWith('#')) return;
            const keyName = line.slice(0, sep).trim();
            const keyValue = line.slice(sep + 1).trim().replace(/^["']|["']$/g, '');
            if (keyName && keyValue) {
                let targetInputId = '';
                const lowerKeyName = keyName.toLowerCase();
                if (lowerKeyName === 'ethereum' || lowerKeyName === 'evm' || lowerKeyName === 'etherscan') {
                    targetInputId = 'apiKeyEthereum';
                } else if (lowerKeyName === 'tron' || lowerKeyName === 'trongrid') {
                    targetInputId = 'apiKeyTron';
                } else if (lowerKeyName === 'tronscan') {
                    targetInputId = 'apiKeyTronscan';
                }

                const targetElement = document.getElementById(targetInputId);
                if (targetElement) {
                    targetElement.value = keyValue;
                    keysLoadedCount++;
                }
            }
        });
        showError(`${keysLoadedCount} ${getText('msg.keys_loaded')}`, true);
    };
    reader.readAsText(file);
}

// --- FUNÇÕES PARA O PAINEL 1248 (Stackbit Style Remodel) ---
function createSeed1248InputPanel(start, end, containerElement) {
    if (!containerElement) return;
    containerElement.innerHTML = ''; // Clear previous content

    const panel = document.createElement('div');
    panel.className = 'word-panel';

    const grid = document.createElement('div');
    grid.className = 'stackbit-grid'; // Nova classe para o grid principal

    for (let i = start; i <= end; i++) {
        const card = document.createElement('div');
        card.className = 'stackbit-card';

        // Header do Card
        const header = document.createElement('div');
        header.className = 'stackbit-card-header';
        header.textContent = `Palavra #${String(i).padStart(2, '0')}`;
        card.appendChild(header);

        // Matrix (Tabela para alinhamento perfeito)
        const table = document.createElement('table');
        table.className = 'stackbit-matrix-table';

        // Header Row (1º, 2º, 3º, 4º)
        const thead = table.createTHead();
        const headerRow = thead.insertRow();
        headerRow.insertCell().outerHTML = '<th></th>'; // Célula vazia canto superior esquerdo
        for (let d = 1; d <= 4; d++) {
            const th = document.createElement('th');
            th.className = 'matrix-col-header';
            th.textContent = `${d}º`;
            headerRow.appendChild(th);
        }

        // Body Rows (1, 2, 4, 8)
        const tbody = table.createTBody();
        const values = ['1', '2', '4', '8'];

        values.forEach(val => {
            const row = tbody.insertRow();

            // Row Label
            const labelCell = row.insertCell();
            labelCell.className = 'matrix-row-label';
            labelCell.textContent = val;

            // Checkboxes
            for (let j = 0; j < 4; j++) {
                const cell = row.insertCell();
                cell.className = 'matrix-cell';

                const checkbox = document.createElement('input');
                checkbox.type = 'checkbox';
                checkbox.value = val;
                checkbox.dataset.wordIndex = i;
                checkbox.dataset.digitIndex = j;

                cell.appendChild(checkbox);
            }
        });

        card.appendChild(table);
        grid.appendChild(card);
    }
    panel.appendChild(grid);
    containerElement.appendChild(panel);
}

function resetSeed1248Panel() {
    const checkboxes = document.querySelectorAll('#view-placa input[type="checkbox"]');
    checkboxes.forEach(cb => cb.checked = false);
}

function update1248Visibility(mode) {
    const panel2 = document.querySelector('#view-placa .panels-container > div:nth-child(2)'); // Wrapper for 13-24
    if (panel2) {
        panel2.style.display = (mode === '24') ? 'block' : 'none';
        // Also clear inputs if hiding? Maybe not, to preserve state if they switch back.
    }
}

// --- INÍCIO DA CORREÇÃO ---
async function convertAndUseSeed1248() {
    // A nova lógica coleta os dados de todas as 24 posições primeiro.
    const allWordsData = [];
    for (let i = 1; i <= 24; i++) {
        const wordDigits = [];
        for (let j = 0; j < 4; j++) {
            // New logic: Select checked inputs directly by data attributes for this specific Word+Digit
            const checkedBoxes = document.querySelectorAll(`input[type="checkbox"][data-word-index='${i}'][data-digit-index='${j}']:checked`);

            let digitSum = 0;
            checkedBoxes.forEach(cb => { digitSum += parseInt(cb.value, 10); });
            wordDigits.push(digitSum);
        }
        allWordsData.push(wordDigits);
    }

    // Filtra apenas as palavras que foram de fato preenchidas (pelo menos um dígito não é zero)
    const filledWordData = allWordsData.filter(digits => digits.some(d => d > 0));

    // Valida o número de palavras preenchidas
    if (filledWordData.length !== 12 && filledWordData.length !== 24) {
        if (filledWordData.length === 0) return showError(getText('msg.no_numbers_panel'));
        return showError(getText('msg.fill_correct_count', { count: filledWordData.length }));
    }

    // Captura a base selecionada (1 ou 0)
    const baseElement = document.querySelector('input[name="seed1248Base"]:checked');
    const baseOffset = baseElement ? parseInt(baseElement.value, 10) : 1;

    try {
        const response = await fetch('/convert_1248_to_seed', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            // Envia apenas os dados das palavras preenchidas e a base
            body: JSON.stringify({
                word_data: filledWordData,
                base_start: baseOffset
            })
        });
        const result = await response.json();
        if (response.ok && result.success) {
            document.getElementById('seedPhrase').value = result.seed_phrase;
            showView('view-busca');
            showError(getText('msg.seed_filled'), true);
        } else {
            throw new Error(result.error || getText('msg.conversion_error'));
        }
    } catch (error) {
        showError(`${getText('msg.error_prefix')}${error.message}`);
    }
}
// --- FIM DA CORREÇÃO ---

// =========================================================================
// NAVEGAÇÃO POR VIEWS (menu lateral)
// =========================================================================
function showView(viewId) {
    document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === viewId));
    document.querySelectorAll('.sidebar-item[data-view]').forEach(b =>
        b.classList.toggle('active', b.getAttribute('data-view') === viewId));
    if (('#' + viewId) !== location.hash) history.replaceState(null, '', '#' + viewId);

    // Inicialização específica de cada ferramenta ao entrar na view.
    try {
        if (viewId === 'view-recuperar') {
            // Herda a seed da busca para o modo passphrase, se ainda vazia.
            const mainSeed = document.getElementById('seedPhrase').value.trim();
            const passSeed = document.getElementById('recPassSeed');
            if (mainSeed && passSeed && !passSeed.value.trim()) passSeed.value = mainSeed;
            switchRecMode(recMode || 'missing');
        } else if (viewId === 'view-decodificar') {
            switchDecodeMode(currentDecodeMode || 'qr');
        }
    } catch (e) { console.error('init view', e); }

    updateInterface();
    document.querySelector('.app-content')?.scrollTo(0, 0);
    window.scrollTo(0, 0);
}

// =========================================================================
// RECUPERAÇÃO DE SEED — VIEW UNIFICADA
// Modos: palavra(s) faltante(s) · corrigir erro/OCR · ordem trocada · passphrase
// =========================================================================
let recMode = 'missing';
function openRecoveryPanel() { showView('view-recuperar'); }

function escapeHtml(s) {
    return String(s == null ? '' : s)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function switchRecMode(mode) {
    recMode = mode;
    document.querySelectorAll('#rec-mode-tabs .mode-tab').forEach(b =>
        b.classList.toggle('active', b.getAttribute('data-mode') === mode));

    const isPass = mode === 'passphrase';
    document.getElementById('rec-pass-group').style.display = isPass ? 'block' : 'none';
    document.getElementById('rec-word-controls').style.display = isPass ? 'none' : 'flex';
    document.getElementById('rec-words-grid').style.display = isPass ? 'none' : 'grid';
    document.getElementById('rec-missing-opt').style.display = (mode === 'missing') ? 'flex' : 'none';

    // Opção "Seed Electrum" vale para faltante, erro/OCR e misto (não BIP39).
    const elGroup = document.getElementById('rec-electrum-group');
    if (elGroup) elGroup.style.display = ['missing', 'typo', 'mixed'].includes(mode) ? 'flex' : 'none';

    const flabel = document.getElementById('rec-filter-label');
    if (flabel) flabel.textContent = isPass ? getText('rec.filter_req') : getText('rec.filter_opt');

    const help = document.getElementById('rec-help');
    const helpKey = {
        missing: 'rec.help_missing', typo: 'rec.help_typo', permutation: 'rec.help_perm',
        passphrase: 'rec.help_pass', mixed: 'rec.help_mixed'
    }[mode];
    if (help) help.innerHTML = getText(helpKey);

    if (!isPass) renderRecWords();
}

function handleRecPaste(event) {
    event.preventDefault();
    const data = (event.clipboardData || window.clipboardData).getData('text');
    if (!data) return;
    const words = data.trim().split(/[\s\n]+/);
    const inputs = document.querySelectorAll('.rec-word-input');
    let start = parseInt(event.target.getAttribute('data-index')) || 0;
    let wi = 0;
    for (let i = start; i < inputs.length && wi < words.length; i++) {
        inputs[i].value = words[wi].replace(/^[0-9]+\.?\s*/, '');
        wi++;
    }
}

function renderRecWords(len) {
    if (len === undefined) {
        const sel = document.getElementById('recLengthSel');
        len = sel ? parseInt(sel.value) : 12;
    }
    const grid = document.getElementById('rec-words-grid');
    grid.innerHTML = '';
    grid.style.display = 'grid';

    const isMissing = recMode === 'missing';
    const isPerm = recMode === 'permutation';
    const isMixed = recMode === 'mixed';
    const unknownPos = isMissing && document.getElementById('recUnknownPos').checked;
    // No modo "não sei a posição", o usuário preenche só as N-1 palavras que tem.
    const count = unknownPos ? (len - 1) : len;
    const ph = isMixed ? 'palavra / ? / ab* / art|act' : 'palavra';

    for (let i = 1; i <= count; i++) {
        const div = document.createElement('div');
        div.className = 'rec-word';
        div.innerHTML =
            `<label>#${String(i).padStart(2, '0')}</label>` +
            `<input type="text" class="rec-word-input" data-index="${i - 1}" placeholder="${ph}">` +
            (isPerm ? `<label class="rec-lock"><input type="checkbox" class="rec-word-lock" data-index="${i - 1}"> <span data-i18n="rec.lock">fixa</span></label>` : '');
        grid.appendChild(div);
        div.querySelector('.rec-word-input').addEventListener('paste', handleRecPaste);
    }
    updateInterface();
}

function _recResultNote(item) {
    if (item.inserted_word !== undefined && typeof item.index === 'number')
        return `${getText('rec.inserted')} #${item.index + 1}: ${escapeHtml(item.inserted_word)}`;
    if (item.filled && item.filled.length)
        return item.filled.map(f => `#${f.index + 1}=${escapeHtml(f.word)}`).join(', ');
    if (item.changed && item.changed.length)
        return item.changed.map(c => `#${c.index + 1}: ${escapeHtml(c.from)}→${escapeHtml(c.to)}`).join(', ');
    return '';
}

function _formatSeedResult(item) {
    const words = item.phrase.split(' ');
    const hi = new Set();
    if (item.filled) item.filled.forEach(f => hi.add(f.index));
    if (item.changed) item.changed.forEach(c => hi.add(c.index));
    if (typeof item.index === 'number' && item.inserted_word !== undefined) hi.add(item.index);
    const rendered = words.map((w, i) => hi.has(i)
        ? `<strong style="color:var(--accent-primary); text-decoration:underline;">${escapeHtml(w)}</strong>`
        : escapeHtml(w)).join(' ');
    const note = _recResultNote(item);
    return `<div style="font-family:monospace; font-size:0.9em;">${rendered}</div>` +
        (note ? `<div style="font-size:0.75em; color:var(--text-secondary); margin-top:4px;">${note}</div>` : '');
}

// Prepara a tabela de resultados (chamado no início do stream).
function prepareRecoveryResults() {
    document.querySelector('#recovery-table tbody').innerHTML = '';
    document.getElementById('recovery-count').textContent = '0';
    document.getElementById('recovery-results').style.display = 'block';
}

// Adiciona UMA candidata à tabela (chamado a cada evento 'result' do stream).
function appendRecoveryRow(item, mode) {
    const tbody = document.querySelector('#recovery-table tbody');
    const tr = document.createElement('tr');
    const tdSeed = document.createElement('td'); tdSeed.style.padding = '8px';
    const tdBal = document.createElement('td'); tdBal.className = 'col-balance';
    tdBal.textContent = '?'; tdBal.style.cssText = 'padding:8px; font-size:0.85em; color:var(--text-tertiary);';
    const tdAct = document.createElement('td');
    const use = document.createElement('button');
    use.className = 'btn-icon-small';
    use.innerHTML = '<i class="ph ph-arrow-right"></i>';
    use.title = getText('rec.use_this');

    // Endereço que casou com o alvo (quando houve filtro): mostra abaixo da seed.
    const matched = item.matched_address
        ? `<div style="font-size:0.72em; color:var(--success-color); margin-top:3px; font-family:monospace;" title="${escapeHtml(item.matched_path || '')}"><i class="ph ph-crosshair"></i> ${escapeHtml(item.matched_address)}</div>`
        : '';

    if (mode === 'passphrase') {
        tdSeed.innerHTML = `<div style="font-family:monospace;">passphrase: <strong style="color:var(--accent-primary)">${escapeHtml(item.passphrase)}</strong></div>` + matched;
        tdBal.textContent = '—';
        use.onclick = () => {
            document.getElementById('seedPhrase').value = document.getElementById('recPassSeed').value.trim();
            document.getElementById('usePassphrase').checked = true;
            document.getElementById('passphraseGroup').style.display = 'block';
            document.getElementById('passphrase').value = item.passphrase;
            document.querySelector('.results-area').style.display = 'none';
            showView('view-busca');
            showError(getText('msg.seed_filled'), true);
        };
    } else {
        tr.setAttribute('data-phrase', item.phrase);
        tdSeed.innerHTML = _formatSeedResult(item) + matched;
        use.onclick = () => {
            document.getElementById('seedPhrase').value = item.phrase;
            document.getElementById('usePassphrase').checked = false;
            document.getElementById('passphraseGroup').style.display = 'none';
            document.querySelector('.results-area').style.display = 'none';
            showView('view-busca');
            showError(getText('msg.seed_filled'), true);
        };
    }
    tdAct.appendChild(use);
    tr.append(tdSeed, tdBal, tdAct);
    tbody.appendChild(tr);
    document.getElementById('recovery-count').textContent =
        tbody.querySelectorAll('tr').length;
}

// Status/erro DESTA aba (view-recuperar). O showError() global escreve em #errorMessage,
// que fica na view-busca e não aparece enquanto o usuário está na recuperação avançada.
function showRecStatus(message, isSuccess = false) {
    const el = document.getElementById('recStatus');
    if (!el) { showError(message, isSuccess); return; }
    el.textContent = message;
    el.style.display = 'block';
    el.style.backgroundColor = isSuccess ? 'rgba(0, 184, 148, 0.1)' : 'rgba(255, 118, 117, 0.1)';
    el.style.color = isSuccess ? 'var(--success-color)' : 'var(--error-color)';
    el.style.borderColor = isSuccess ? 'var(--success-color)' : 'var(--error-color)';
    setTimeout(() => el.scrollIntoView({ behavior: 'smooth', block: 'center' }), 100);
}

// id da recuperação em andamento (para o botão Cancelar). Gerado a cada execução.
let recoverySearchId = null;

function _fmtTempo(seg) {
    if (seg === null || seg === undefined) return '';
    seg = Math.round(seg);
    if (seg < 60) return seg + 's';
    const m = Math.floor(seg / 60), s = seg % 60;
    if (m < 60) return `${m}min ${s}s`;
    return `${Math.floor(m / 60)}h ${m % 60}min`;
}

function setRecProgress(visible, pct, text) {
    const box = document.getElementById('recProgress');
    if (!box) return;
    box.style.display = visible ? 'block' : 'none';
    if (pct !== null && pct !== undefined)
        document.getElementById('recProgressBar').style.width = Math.min(100, pct) + '%';
    if (text !== undefined) document.getElementById('recProgressText').textContent = text;
}

async function cancelRecovery() {
    if (!recoverySearchId) return;
    try {
        await fetch('/cancel_search', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ search_id: recoverySearchId })
        });
        setRecProgress(true, null, getText('rec.cancelling'));
    } catch (e) { /* silencioso */ }
}

// Monta o payload do modo atual, validando a entrada. Lança Error com mensagem amigável.
function buildRecoveryPayload(addr, net) {
    if (recMode === 'passphrase') {
        const seed = document.getElementById('recPassSeed').value.trim();
        if (!seed) throw new Error(getText('adv.err_seed'));
        if (!addr) throw new Error(getText('adv.err_target'));
        const passphrases = document.getElementById('recPassList').value.split('\n').map(s => s.trim()).filter(Boolean);
        const masks = document.getElementById('recPassMasks').value.split('\n').map(s => s.trim()).filter(Boolean);
        if (!passphrases.length && !masks.length) throw new Error(getText('rec.err_pplist'));
        return { mode: 'passphrase', seed_phrase: seed, passphrases, masks, filter_address: addr, filter_network: net };
    }
    const inputs = Array.from(document.querySelectorAll('.rec-word-input'));
    const words = inputs.map(i => i.value.trim().toLowerCase());
    if (recMode === 'missing') {
        const unknownPos = document.getElementById('recUnknownPos').checked;
        if (unknownPos) {
            const filled = words.filter(Boolean);
            if (![11, 14, 17, 20, 23].includes(filled.length))
                throw new Error(getText('rec.err_unknown'));
            return { mode: 'missing_unknown', words: filled, filter_address: addr, filter_network: net };
        }
        const blanks = words.filter(w => !w || w === '?').length;
        if (blanks < 1 || blanks > 2) throw new Error(getText('rec.err_missing'));
        return { mode: 'missing', words, filter_address: addr, filter_network: net };
    }
    if (recMode === 'typo') {
        if (words.every(w => !w)) throw new Error(getText('rec.err_typo'));
        return { mode: 'typo', words, filter_address: addr, filter_network: net };
    }
    if (recMode === 'permutation') {
        const fixed = Array.from(document.querySelectorAll('.rec-word-lock:checked'))
            .map(c => parseInt(c.getAttribute('data-index')));
        return { mode: 'permutation', words, fixed_indices: fixed, filter_address: addr, filter_network: net };
    }
    if (recMode === 'mixed') {
        // Cada campo vira um "spec": vazio/"?" = ilegível; "ab*" = começa com ab;
        // "art|act" = uma dessas; qualquer outra coisa = palavra conhecida.
        const specs = words.map(v => {
            if (!v || v === '?') return { type: 'any' };
            if (v.endsWith('*')) return { type: 'prefix', value: v.slice(0, -1) };
            if (v.includes('|')) return { type: 'options', words: v.split('|').map(s => s.trim()).filter(Boolean) };
            return { type: 'known', word: v };
        });
        if (!specs.some(s => s.type !== 'known'))
            throw new Error(getText('rec.err_mixed'));
        return { mode: 'mixed', position_specs: specs, filter_address: addr, filter_network: net };
    }
    throw new Error('Modo inválido.');
}

async function runRecovery() {
    const btn = document.getElementById('btnRecRun');
    const cancelBtn = document.getElementById('btnRecCancel');
    const orig = btn.innerHTML;
    const addr = document.getElementById('recFilterAddress').value.trim();
    const net = document.getElementById('recFilterNetwork').value;
    const recStatusEl = document.getElementById('recStatus');
    if (recStatusEl) recStatusEl.style.display = 'none';
    const effectiveMode = recMode;

    let payload;
    try {
        payload = buildRecoveryPayload(addr, net);
    } catch (e) {
        showRecStatus(getText('msg.error_prefix') + e.message);
        return;
    }

    // Opção "Seed Electrum": muda a validação (prefixo de versão, não checksum BIP39).
    const elChk = document.getElementById('recElectrum');
    if (elChk && elChk.checked && ['missing', 'typo', 'mixed'].includes(effectiveMode))
        payload.scheme = 'electrum';

    recoverySearchId = 'rec_' + Date.now() + '_' + Math.random().toString(36).slice(2, 8);
    payload.search_id = recoverySearchId;

    btn.disabled = true;
    btn.innerHTML = `<span class="spinner"></span> ${getText('btn.recovering')}`;
    if (cancelBtn) cancelBtn.style.display = 'inline-flex';
    prepareRecoveryResults();
    setRecProgress(true, 0, getText('rec.starting'));

    let shown = 0;
    try {
        const resp = await fetch('/recover_stream', {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload)
        });
        if (!resp.ok) {
            let msg = getText('msg.request_error');
            try { const j = await resp.json(); if (j.error) msg = j.error; } catch (e) { }
            throw new Error(msg);
        }

        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        let doneEv = null, errorMsg = null;

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split('\n');
            buffer = lines.pop();
            for (const line of lines) {
                if (!line.trim()) continue;
                let msg;
                try { msg = JSON.parse(line); } catch (e) { continue; }
                if (msg.type === 'result') {
                    appendRecoveryRow(msg.candidate, effectiveMode);
                    shown++;
                } else if (msg.type === 'progress') {
                    const pct = (msg.total && msg.checked) ? (msg.checked / msg.total) * 100 : null;
                    const parts = [];
                    if (msg.total) parts.push(`${(msg.checked || 0).toLocaleString('pt-BR')} de ${msg.total.toLocaleString('pt-BR')}`);
                    if (typeof msg.found === 'number') parts.push(`${msg.found} ${getText('rec.found_label')}`);
                    if (msg.eta !== null && msg.eta !== undefined) parts.push(`~${_fmtTempo(msg.eta)} ${getText('rec.remaining')}`);
                    setRecProgress(true, pct, parts.join(' · '));
                } else if (msg.type === 'done') {
                    doneEv = msg;
                } else if (msg.type === 'error') {
                    errorMsg = msg.message;
                }
            }
        }

        setRecProgress(false);
        if (errorMsg) throw new Error(errorMsg);

        // Sufixo informando esquema/idioma detectado.
        let suf = '';
        if (doneEv && doneEv.scheme === 'electrum') suf = ' (Electrum)';
        else if (doneEv && doneEv.language && doneEv.language !== 'inglês') suf = ` (idioma: ${doneEv.language})`;

        if (doneEv && doneEv.cancelled) {
            showRecStatus(getText('rec.cancelled_msg').replace('{n}', shown) + suf, shown > 0);
        } else if (shown === 0) {
            showRecStatus(getText('adv.none') + suf, false);
        } else if (doneEv && doneEv.truncated) {
            const msg = getText('rec.truncated')
                .replace('{shown}', doneEv.shown.toLocaleString('pt-BR'))
                .replace('{total}', doneEv.total_found.toLocaleString('pt-BR'));
            showRecStatus(msg + suf, false);
        } else {
            showRecStatus(getText('rec.done_msg').replace('{n}', shown) + suf, true);
        }
    } catch (e) {
        setRecProgress(false);
        showRecStatus(getText('msg.error_prefix') + e.message);
    } finally {
        recoverySearchId = null;
        btn.disabled = false;
        btn.innerHTML = orig;
        if (cancelBtn) cancelBtn.style.display = 'none';
    }
}

async function runBatchBalanceCheck() {
    const rows = document.querySelectorAll('#recovery-table tbody tr');
    if (rows.length === 0) return;

    const candidates = [];
    rows.forEach(row => {
        const phrase = row.getAttribute('data-phrase');
        if (phrase) candidates.push({ phrase: phrase });
    });



    if (candidates.length > 500 && !confirm(getText('msg.batch_check_confirm', { count: candidates.length }))) {
        return;
    }

    const apiKeys = {
        ethereum: document.getElementById('apiKeyEthereum')?.value.trim() ?? '',
        tron: document.getElementById('apiKeyTron')?.value.trim() ?? '',
        tronscan: document.getElementById('apiKeyTronscan')?.value.trim() ?? ''
    };

    // O lote consulta ETH e TRX: sem chave Etherscan o lado ETH volta vazio.
    if (!confirmMissingEvmKey(['ETH'], apiKeys.ethereum)) {
        return;
    }

    const btn = document.getElementById('btnBatchCheck');
    btn.disabled = true;
    document.getElementById('batchProgress').style.display = 'block';

    try {
        const response = await fetch('/batch_check_balances', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ candidates: candidates, api_keys: apiKeys })
        });

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;

            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split('\n');
            buffer = lines.pop(); // Keep incomplete line

            for (const line of lines) {
                if (!line.trim()) continue;
                try {
                    const msg = JSON.parse(line);
                    if (msg.type === 'start') {
                        // Init
                    } else if (msg.type === 'progress') {
                        const pct = (msg.current / msg.total) * 100;
                        document.getElementById('batchProgressBar').style.width = `${pct}%`;
                        document.getElementById('batchStatusText').textContent = msg.message;
                    } else if (msg.type === 'update') {
                        // Find row
                        const row = rows[msg.index];
                        if (row) {
                            const tdBalance = row.querySelector('.col-balance');
                            if (tdBalance) {
                                if (msg.has_funds) {
                                    tdBalance.innerHTML = `<span style="color: #4cd964; font-weight: bold;">${msg.balance_msg}</span>`;
                                    row.style.background = 'rgba(76, 217, 100, 0.1)';
                                } else {
                                    tdBalance.textContent = "-";
                                    tdBalance.style.color = "#555";
                                }
                            }
                        }
                    }
                } catch (e) { console.error("JSON error", e); }
            }
        }

    } catch (e) {
        alert(getText('msg.error_prefix') + e.message);
    } finally {
        btn.disabled = false;
        document.getElementById('batchStatusText').textContent = getText('text.batch_done');
    }
}




// =========================================================================
// DECODIFICAÇÃO DE QR / PLACA POR PREFIXO
// =========================================================================
let decodedSeedCandidate = '';
let currentDecodeMode = 'qr';

function openDecodeImagePanel() { showView('view-decodificar'); }

function switchDecodeMode(mode) {
    currentDecodeMode = mode;
    document.querySelectorAll('#view-decodificar .mode-tab').forEach(b =>
        b.classList.toggle('active', b.getAttribute('data-dmode') === mode));
    document.getElementById('decode-file-group').style.display = (mode === 'prefixes') ? 'none' : 'block';
    document.getElementById('decode-prefix-group').style.display = (mode === 'prefixes') ? 'block' : 'none';
}

function _showDecodeResult(html, seedCandidate) {
    document.getElementById('decode-result').style.display = 'block';
    document.getElementById('decode-result-body').innerHTML = html;
    decodedSeedCandidate = seedCandidate || '';
    document.getElementById('decode-use-btn').style.display = seedCandidate ? 'inline-flex' : 'none';
}

function useDecodedSeed() {
    if (!decodedSeedCandidate) return;
    document.getElementById('seedPhrase').value = decodedSeedCandidate;
    showView('view-busca');
    showError(getText('msg.seed_filled'), true);
}

function _wordsFromResolved(detail) {
    // Monta uma seed a partir do casamento por token; usa a 1ª sugestão quando não exato.
    return detail.map(t => t.word || (t.suggestions && t.suggestions[0]) || `[${t.input}]`).join(' ');
}

async function runDecodeImage() {
    const mode = currentDecodeMode;
    try {
        if (mode === 'prefixes') {
            const raw = document.getElementById('decodePrefixInput').value.trim();
            const words = raw.split(/[\s\n]+/).filter(Boolean);
            const resp = await fetch('/decode_physical', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ mode: 'prefixes', words })
            });
            const data = await resp.json();
            if (!resp.ok) throw new Error(data.error);
            const rows = data.result.map(r =>
                `<div>${escapeHtml(r.input)} → <strong style="color:var(--accent-primary)">${escapeHtml(r.word || '?')}</strong>` +
                (r.word ? '' : ` <span style="color:#aaa">(${(r.suggestions || []).map(escapeHtml).join(', ') || 'sem sugestão'})</span>`) +
                `</div>`).join('');
            _showDecodeResult(rows, _wordsFromResolved(data.result));
            return;
        }
        // QR: upload de imagem
        const fileInput = document.getElementById('decodeImageFile');
        if (!fileInput.files.length) return showError(getText('decode.no_file'));
        const fd = new FormData();
        fd.append('image', fileInput.files[0]);
        fd.append('mode', 'qr');
        const resp = await fetch('/decode_image', { method: 'POST', body: fd });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error);

        const decoded = data.decoded || [];
        if (!decoded.length) return _showDecodeResult(getText('decode.nothing'), '');
        const best = decoded.find(s => s.trim().split(/\s+/).length >= 12) || decoded[0];
        _showDecodeResult(decoded.map(d => `<div>${escapeHtml(d)}</div>`).join(''), best);
    } catch (e) {
        showError(getText('msg.error_prefix') + e.message);
    }
}

// =========================================================================
// IDENTIFICAR TIPO DE SEED (offline, rota /identify_seed)
// =========================================================================
let identifiedSeedCandidate = '';
let identifiedPerfil = '';

function identFromSearch() {
    const main = document.getElementById('seedPhrase').value.trim();
    if (!main) return showError(getText('ident.no_search_seed'));
    document.getElementById('identSeedInput').value = main;
    runIdentifySeed();
}

function useIdentifiedSeed() {
    if (!identifiedSeedCandidate) return;
    document.getElementById('seedPhrase').value = identifiedSeedCandidate;
    showView('view-busca');
    detectSeedOnMainPage(true);
}

function _identBadge(conf) {
    const map = {
        'alta':    ['var(--success-color)', 'var(--success-soft)', 'ident.conf_high'],
        'média':   ['var(--warning-color)', 'var(--warning-soft)', 'ident.conf_medium'],
        'baixa':   ['var(--warning-color)', 'var(--warning-soft)', 'ident.conf_low'],
        'nenhuma': ['var(--error-color)',   'var(--error-soft)',   'ident.conf_none'],
    };
    const [c, bg, key] = map[conf] || map['nenhuma'];
    return `<span style="font-size:0.72rem; font-weight:600; padding:2px 8px; border-radius:999px; color:${c}; background:${bg}; border:1px solid ${c};">${escapeHtml(getText(key))}</span>`;
}

async function runIdentifySeed() {
    const raw = document.getElementById('identSeedInput').value.trim();
    if (!raw) return showError(getText('ident.empty'));
    const box = document.getElementById('ident-result');
    const body = document.getElementById('ident-result-body');
    const useBtn = document.getElementById('ident-use-btn');
    try {
        const resp = await fetch('/identify_seed', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ seed: raw })
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error);
        const r = data.result;

        let html = `<div style="font-size:0.85rem; color:var(--text-secondary); margin-bottom:10px;">` +
            `${escapeHtml(getText('ident.words'))}: <strong>${r.entrada_palavras}</strong></div>`;

        html += (r.candidatos || []).map(c => `
            <div style="border:1px solid var(--border-color); border-radius:var(--radius-md); padding:12px 14px; margin-bottom:10px; background:var(--bg-card);">
                <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
                    <strong style="font-size:1rem;">${escapeHtml(c.tipo)}</strong> ${_identBadge(c.confianca)}
                    ${c.checksum_ok === true ? `<span style="font-size:0.75rem; color:var(--success-color);"><i class="ph ph-check-circle"></i> ${escapeHtml(getText('ident.checksum_ok'))}</span>` : ''}
                </div>
                <div style="font-size:0.85rem; margin-top:6px;">${escapeHtml(c.detalhe)}</div>
                ${c.proximo_passo ? `<div style="font-size:0.85rem; margin-top:6px;"><i class="ph ph-arrow-right"></i> <strong>${escapeHtml(getText('ident.next'))}:</strong> ${escapeHtml(c.proximo_passo)}</div>` : ''}
            </div>`).join('');

        if ((r.palavras_desconhecidas || []).length) {
            html += `<div style="font-size:0.85rem; margin:8px 0;"><strong>${escapeHtml(getText('ident.unknown'))}</strong><ul style="margin:4px 0 0 18px;">` +
                r.palavras_desconhecidas.map(u => `<li>#${u.pos} <code>${escapeHtml(u.palavra)}</code>` +
                    (u.sugestoes.length ? ` → ${u.sugestoes.map(escapeHtml).join(', ')}` : '') + `</li>`).join('') +
                `</ul></div>`;
        }

        const listas = Object.entries(r.listas || {});
        if (listas.length) {
            html += `<details style="font-size:0.8rem; margin-top:6px;"><summary>${escapeHtml(getText('ident.lists'))}</summary>` +
                `<div style="font-family:var(--font-mono); margin-top:6px;">` +
                listas.map(([k, v]) => `${escapeHtml(k)}: ${escapeHtml(v)}`).join('<br>') + `</div></details>`;
        }

        (r.avisos || []).forEach(a => {
            html += `<div style="font-size:0.85rem; margin-top:8px; color:var(--warning-color);"><i class="ph ph-warning"></i> ${escapeHtml(a)}</div>`;
        });
        html += `<div style="font-size:0.8rem; margin-top:10px; color:var(--text-secondary);"><i class="ph ph-info"></i> ${escapeHtml(getText('ident.passphrase_note'))}</div>`;
        if (r.sha256) {
            html += `<div style="font-size:0.75rem; margin-top:6px; color:var(--text-tertiary); font-family:var(--font-mono); word-break:break-all;">SHA-256: ${escapeHtml(r.sha256)}</div>`;
        }

        body.innerHTML = html;
        box.style.display = 'block';

        // Só oferece levar para a busca quando o tipo é derivável pela Fenix (hoje só BIP39).
        const derivable = (r.candidatos || []).some(c => c.checksum_ok && DERIVATION_PRESETS[c.perfil]);
        identifiedSeedCandidate = derivable ? raw.replace(/\s+/g, ' ').trim() : '';
        identifiedPerfil = ((r.candidatos || []).find(c => c.checksum_ok && DERIVATION_PRESETS[c.perfil]) || {}).perfil || '';
        useBtn.style.display = derivable ? 'inline-flex' : 'none';
    } catch (e) {
        showError(getText('msg.error_prefix') + e.message);
    }
}

// =========================================================================
// DETECÇÃO AUTOMÁTICA NA PÁGINA PRINCIPAL
// Ao colar a seed, identifica o tipo e marca redes/tipos/índices adequados.
// =========================================================================
const DERIVATION_PRESETS = {
    bip39: {
        networks: ['BTC', 'ETH', 'BSC', 'MATIC', 'TRX', 'SOL'],
        btc: ['P2PKH', 'P2SH', 'BECH32', 'TAPROOT'],
        accounts: '0', indexes: '0-4', change: [0, 1], wallet: 'comuns',
    },
    slip39: {
        networks: ['BTC', 'ETH', 'BSC', 'MATIC', 'TRX', 'SOL'],
        btc: ['P2PKH', 'P2SH', 'BECH32', 'TAPROOT'],
        accounts: '0', indexes: '0-4', change: [0, 1], wallet: 'trezor',
    },
    electrum_standard: { networks: ['BTC'], btc: ['P2PKH'], accounts: '0', indexes: '0-19', change: [0, 1], wallet: 'fenix' },
    electrum_segwit:   { networks: ['BTC'], btc: ['BECH32'], accounts: '0', indexes: '0-19', change: [0, 1], wallet: 'fenix' },
    electrum_v1:       { networks: ['BTC'], btc: ['P2PKH'], accounts: '0', indexes: '0-19', change: [0, 1], wallet: 'fenix' },
};
const PERFIL_PRIORITY = ['bip39', 'slip39', 'electrum_standard', 'electrum_segwit', 'electrum_v1', 'monero'];
let _seedDetectTimer = null;
let _lastDetectedSeed = '';

function applyDerivationPreset(perfil) {
    const p = DERIVATION_PRESETS[perfil];
    if (!p) return false;
    document.querySelectorAll('input[name="network"]').forEach(cb => { cb.checked = p.networks.includes(cb.value); });
    const btc = document.getElementById('btcCheckbox');
    if (btc) btc.dispatchEvent(new Event('change'));
    document.querySelectorAll('input[name="btcAddressType"]').forEach(cb => { cb.checked = p.btc.includes(cb.value); });
    document.getElementById('accountRange').value = p.accounts;
    document.getElementById('indexRange').value = p.indexes;
    document.querySelectorAll('input[name="changeType"]').forEach(cb => { cb.checked = p.change.includes(parseInt(cb.value)); });
    const sel = document.getElementById('walletPreset');
    if (sel && p.wallet) { sel.value = p.wallet; renderWalletPaths(); }
    return true;
}

// =========================================================================
// CARTEIRAS COMERCIAIS: caminhos de derivação por carteira
// {a}=conta, {c}=cadeia (change), {i}=índice — preenchidos pelos campos da busca.
// Fontes: docs oficiais Exodus e Phantom, guia TRON, kobe-evm/kobe-sol (estilos por carteira).
// =========================================================================
const _BTC4 = (acc = "{a}") => [
    { network: 'BTC', path: `m/44'/0'/${acc}'/{c}/{i}`, addr_type: 'P2PKH' },
    { network: 'BTC', path: `m/49'/0'/${acc}'/{c}/{i}`, addr_type: 'P2SH' },
    { network: 'BTC', path: `m/84'/0'/${acc}'/{c}/{i}`, addr_type: 'BECH32' },
    { network: 'BTC', path: `m/86'/0'/${acc}'/{c}/{i}`, addr_type: 'TAPROOT' },
];
const _EVM = (path) => ['ETH', 'BSC', 'MATIC'].map(n => ({ network: n, path }));
const WALLET_PRESETS = {
    metamask: [..._EVM("m/44'/60'/0'/0/{i}")],
    trust: [
        { network: 'BTC', path: "m/84'/0'/0'/{c}/{i}", addr_type: 'BECH32' },
        ..._EVM("m/44'/60'/0'/0/{i}"),
        { network: 'TRX', path: "m/44'/195'/0'/0/{i}" },
        { network: 'SOL', path: "m/44'/501'/{i}'" },
    ],
    exodus: [
        { network: 'BTC', path: "m/44'/0'/0'/{c}/{i}", addr_type: 'P2PKH' },
        { network: 'BTC', path: "m/84'/0'/0'/{c}/{i}", addr_type: 'BECH32' },
        { network: 'BTC', path: "m/86'/0'/0'/{c}/{i}", addr_type: 'TAPROOT' },
        ..._EVM("m/44'/60'/0'/0/{i}"),
        { network: 'TRX', path: "m/44'/195'/0'/0'/{i}'" },
        { network: 'SOL', path: "m/44'/501'/0'/0'" },
        { network: 'SOL', path: "m/44'/501'/0'" },
        { network: 'LTC', path: "m/44'/2'/0'/0/{i}" },
        { network: 'DOGE', path: "m/44'/3'/0'/0/{i}" },
    ],
    ledger_live: [
        ..._BTC4("{a}"),
        ..._EVM("m/44'/60'/{i}'/0/0"),
        { network: 'SOL', path: "m/44'/501'/{i}'/0'/0'" },
        { network: 'SOL', path: "m/44'/501'/{i}'" },
    ],
    ledger_legacy: [..._EVM("m/44'/60'/0'/{i}")],
    trezor: [
        ..._BTC4("{a}"),
        ..._EVM("m/44'/60'/0'/0/{i}"),
        { network: 'SOL', path: "m/44'/501'/{i}'/0'" },
    ],
    phantom: [
        { network: 'SOL', path: "m/44'/501'/{i}'/0'" },
        { network: 'SOL', path: "m/44'/501'/{i}'" },
        ..._EVM("m/44'/60'/0'/0/{i}"),
        ..._EVM("m/44'/60'/1'/0/{i}"),
        { network: 'BTC', path: "m/84'/0'/0'/0/{i}", addr_type: 'BECH32' },
        { network: 'BTC', path: "m/86'/0'/0'/0/{i}", addr_type: 'TAPROOT' },
    ],
    solflare: [
        { network: 'SOL', path: "m/44'/501'/{i}'/0'" },
        { network: 'SOL', path: "m/44'/501'/{i}'" },
    ],
    tronlink: [
        { network: 'TRX', path: "m/44'/195'/0'/0/{i}" },
        { network: 'TRX', path: "m/44'/195'/{i}'/0/0" },
    ],
};
WALLET_PRESETS.comuns = [
    ..._BTC4("{a}"),
    ..._EVM("m/44'/60'/{a}'/{c}/{i}"),
    ..._EVM("m/44'/60'/{i}'/0/0"),
    { network: 'TRX', path: "m/44'/195'/{a}'/{c}/{i}" },
    { network: 'SOL', path: "m/44'/501'/{i}'/0'" },
    { network: 'SOL', path: "m/44'/501'/{i}'" },
    { network: 'SOL', path: "m/44'/501'/{i}'/0'/0'" },
];
const WALLET_NAMES = {
    metamask: 'MetaMask', trust: 'Trust Wallet', exodus: 'Exodus', ledger_live: 'Ledger Live',
    ledger_legacy: 'Ledger Legacy/MEW', trezor: 'Trezor', phantom: 'Phantom', solflare: 'Solflare',
    tronlink: 'TronLink', comuns: '',
};

function _walletPaths(key) {
    if (key === 'fenix') return null;
    if (key === 'todas') {
        // União de todas as carteiras + variações "comuns" + demais redes EVM e UTXO no caminho padrão.
        const extraEvm = ['BASE', 'OPTIMISM', 'ARBITRUM', 'AVAX', 'GNOSIS', 'LINEA', 'SCROLL', 'BLAST']
            .map(n => ({ network: n, path: "m/44'/60'/{a}'/{c}/{i}", wallet: '' }));
        const extraUtxo = [
            { network: 'LTC', path: "m/44'/2'/{a}'/{c}/{i}", wallet: '' },
            { network: 'DOGE', path: "m/44'/3'/{a}'/{c}/{i}", wallet: '' },
            { network: 'DASH', path: "m/44'/5'/{a}'/{c}/{i}", wallet: '' },
            { network: 'BCH', path: "m/44'/145'/{a}'/{c}/{i}", wallet: '' },
            { network: 'ZEC', path: "m/44'/133'/{a}'/{c}/{i}", wallet: '' },
        ];
        return Object.keys(WALLET_PRESETS)
            .flatMap(k => WALLET_PRESETS[k].map(p => ({ ...p, wallet: WALLET_NAMES[k] })))
            .concat(extraEvm, extraUtxo);
    }
    return (WALLET_PRESETS[key] || []).map(p => ({ ...p, wallet: WALLET_NAMES[key] || '' }));
}

function currentCustomPaths(selectedNetworks) {
    const sel = document.getElementById('walletPreset');
    const paths = _walletPaths(sel ? sel.value : 'fenix');
    if (!paths) return null;
    return paths.filter(p => selectedNetworks.includes(p.network));
}

function renderWalletPaths() {
    const sel = document.getElementById('walletPreset');
    const box = document.getElementById('walletPathsBox');
    if (!sel || !box) return;
    const paths = _walletPaths(sel.value);
    if (!paths) { box.innerHTML = escapeHtml(getText('wallet.fenix_help')); return; }
    const uniq = [...new Map(paths.map(p => [p.network + p.path, p])).values()];
    box.innerHTML = uniq.map(p => `${escapeHtml(p.network)} ${escapeHtml(p.path)}`).join('<br>') +
        `<div style="font-family:var(--font-sans); margin-top:4px;">${escapeHtml(getText('wallet.legend'))}</div>`;
}

function onWalletPresetChange() {
    const sel = document.getElementById('walletPreset');
    const paths = _walletPaths(sel.value);
    if (paths) {
        const nets = new Set(paths.map(p => p.network));
        document.querySelectorAll('input[name="network"]').forEach(cb => { cb.checked = nets.has(cb.value); });
        const btc = document.getElementById('btcCheckbox');
        if (btc) btc.dispatchEvent(new Event('change'));
        // tipos BTC vêm do próprio caminho; mantém todos marcados para não bloquear a busca
        document.querySelectorAll('input[name="btcAddressType"]').forEach(cb => { cb.checked = true; });
    }
    renderWalletPaths();
}

function _presetSummary(perfil) {
    const p = DERIVATION_PRESETS[perfil];
    if (!p) return '';
    const btcNames = { P2PKH: '1...', P2SH: '3...', BECH32: 'bc1q...', TAPROOT: 'bc1p...' };
    const nets = p.networks.map(n => n === 'BTC' ? `BTC (${p.btc.map(t => btcNames[t]).join(', ')})` : n).join(', ');
    return getText('auto.summary', { nets, idx: p.indexes });
}

function _setBanner(html, kind) {
    const b = document.getElementById('seedTypeBanner');
    if (!b) return;
    if (!html) { b.style.display = 'none'; b.innerHTML = ''; return; }
    const colors = {
        ok:   ['var(--success-color)', 'var(--success-soft)'],
        warn: ['var(--warning-color)', 'var(--warning-soft)'],
        err:  ['var(--error-color)',   'var(--error-soft)'],
        info: ['var(--border-color)',  'var(--bg-muted)'],
    }[kind] || ['var(--border-color)', 'var(--bg-muted)'];
    b.style.borderColor = colors[0];
    b.style.background = colors[1];
    b.innerHTML = html;
    b.style.display = 'block';
}

function openSeedInMonero() {
    const seed = document.getElementById('seedPhrase').value.trim();
    if (!seed) return;
    sessionStorage.setItem('fenixMoneroSeed', seed);
    window.location.href = '/monero';
}

function openSeedDetails() {
    document.getElementById('identSeedInput').value = document.getElementById('seedPhrase').value.trim();
    showView('view-identificar');
    runIdentifySeed();
}

async function detectSeedOnMainPage(force = false) {
    const raw = document.getElementById('seedPhrase').value.trim();
    const words = raw.split(/[\s,;]+/).filter(Boolean);
    if (!raw || (words.length < 12 && raw.length < 30)) { _setBanner(''); _lastDetectedSeed = ''; return; }
    if (!force && raw === _lastDetectedSeed) return;
    _lastDetectedSeed = raw;
    try {
        const resp = await fetch('/identify_seed', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ seed: raw })
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error);
        const cands = data.result.candidatos || [];
        const best = PERFIL_PRIORITY.map(p => cands.find(c => c.perfil === p && c.checksum_ok)).find(Boolean)
                  || cands.find(c => c.perfil) || cands[0];
        const details = ` <a href="#" onclick="openSeedDetails(); return false;">${escapeHtml(getText('auto.details'))}</a>`;
        const tipo = best ? `<strong>${escapeHtml(best.tipo)}</strong>` : '';

        if (best && DERIVATION_PRESETS[best.perfil]) {
            const auto = document.getElementById('autoDerivation');
            if (!auto || auto.checked) {
                applyDerivationPreset(best.perfil);
                _setBanner(`<i class="ph ph-check-circle"></i> ${escapeHtml(getText('auto.detected'))}: ${tipo}.<br>` +
                    `${escapeHtml(_presetSummary(best.perfil))}` +
                    (best.perfil.startsWith('electrum') ? `<br><i class="ph ph-info"></i> ${escapeHtml(getText('auto.electrum_btc_only'))}` : '') +
                    details, 'ok');
            } else {
                _setBanner(`<i class="ph ph-check-circle"></i> ${escapeHtml(getText('auto.detected'))}: ${tipo}. ` +
                    `<a href="#" onclick="applyDerivationPreset('${best.perfil}'); return false;">${escapeHtml(getText('auto.apply'))}</a> ·` + details, 'info');
            }
        } else if (best && best.perfil === 'monero') {
            _setBanner(`<i class="ph ph-arrow-square-out"></i> ${escapeHtml(getText('auto.detected'))}: ${tipo}. ` +
                `${escapeHtml(getText('auto.monero'))} <button class="btn btn-primary btn-sm" style="margin-left:6px;" onclick="openSeedInMonero()">` +
                `${escapeHtml(getText('auto.open_monero'))}</button>` + details, 'warn');
        } else if (best && best.checksum_ok) {
            _setBanner(`<i class="ph ph-warning"></i> ${escapeHtml(getText('auto.detected'))}: ${tipo}. ` +
                `${/^SLIP39/.test(best.tipo) ? '' : escapeHtml(getText('auto.unsupported'))} ${escapeHtml(best.proximo_passo || '')}` + details, 'warn');
        } else {
            _setBanner(`<i class="ph ph-x-circle"></i> ${escapeHtml(getText('auto.not_identified'))}` + details, 'err');
        }
    } catch (e) {
        _setBanner('');
        console.warn('Detecção de seed falhou:', e);
    }
}

// --- EVENT LISTENERS ---
document.addEventListener('DOMContentLoaded', () => {
    const seedEl = document.getElementById('seedPhrase');
    if (seedEl) {
        seedEl.addEventListener('input', () => {
            clearTimeout(_seedDetectTimer);
            _seedDetectTimer = setTimeout(() => detectSeedOnMainPage(), 500);
        });
    }
    renderWalletPaths();
    const autoEl = document.getElementById('autoDerivation');
    if (autoEl) {
        autoEl.checked = localStorage.getItem('fenixAutoDerivation') !== 'off';
        autoEl.addEventListener('change', () => {
            localStorage.setItem('fenixAutoDerivation', autoEl.checked ? 'on' : 'off');
            if (autoEl.checked) detectSeedOnMainPage(true);
        });
    }
    const btcCheckbox = document.getElementById('btcCheckbox');
    const btcAddressTypesDiv = document.querySelector('.btc-address-types');
    btcCheckbox.addEventListener('change', () => {
        btcAddressTypesDiv.style.display = btcCheckbox.checked ? 'block' : 'none';
    });
    if (btcCheckbox.checked) btcAddressTypesDiv.style.display = 'block';

    const usePassphraseCheckbox = document.getElementById('usePassphrase');
    const passphraseGroup = document.getElementById('passphraseGroup');
    usePassphraseCheckbox.addEventListener('change', () => {
        passphraseGroup.style.display = usePassphraseCheckbox.checked ? 'block' : 'none';
        if (!usePassphraseCheckbox.checked) document.getElementById('passphrase').value = '';
    });

    document.getElementById('searchButton').addEventListener('click', searchAddresses);

    const apiKeyUploadInput = document.getElementById('apiKeyUpload');
    apiKeyUploadInput.addEventListener('change', () => {
        uploadApiKeys(apiKeyUploadInput.files[0]);
    });

    // Gera a grade da Placa 1248 dentro da sua view.
    const panelsContainer = document.querySelector('#view-placa .panels-container');
    if (panelsContainer) {
        panelsContainer.innerHTML = '';
        const panelWrapper1 = document.createElement('div');
        const panelWrapper2 = document.createElement('div');
        panelsContainer.append(panelWrapper1, panelWrapper2);
        createSeed1248InputPanel(1, 12, panelWrapper1);
        createSeed1248InputPanel(13, 24, panelWrapper2);
        update1248Visibility('12');
    }

    // Sincroniza o switch de tema com o valor já aplicado no <html> pelo script do <head>.
    const themeToggle = document.getElementById('themeToggle');
    if (themeToggle) themeToggle.checked = (document.documentElement.getAttribute('data-theme') === 'dark');

    // View inicial: usa o hash (deep-link vindo da página Monero) ou "Buscar Ativos".
    const initial = (location.hash || '').replace('#', '');
    const validViews = ['view-busca', 'view-recuperar', 'view-decodificar', 'view-placa'];
    showView(validViews.includes(initial) ? initial : 'view-busca');
    updateInterface();
});
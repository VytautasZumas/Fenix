/**
 * Monero Page JavaScript
 * Dedicated page for Monero wallet operations
 */

// Elements
const startBtn = document.getElementById('startMoneroDeriveBtn');
const progressSection = document.getElementById('progressSection');
const resultsSection = document.getElementById('resultsSection');
const activityLog = document.getElementById('activityLog');
const walletInfo = document.getElementById('walletInfo');
const statusDot = document.getElementById('statusDot');
const rpcStatusText = document.getElementById('rpcStatusText');
const progressFill = document.getElementById('progressFill');
const progressText = document.getElementById('progressText');
const progressPercent = document.getElementById('progressPercent');
const progressStatus = document.getElementById('progressStatus');
const walletAddress = document.getElementById('walletAddress');
const connectedNode = document.getElementById('connectedNode');
const resultsContent = document.getElementById('resultsContent');

// State
let foundAddresses = [];
let currentNode = '';

// Check RPC status on load
window.addEventListener('load', async () => {
    await checkRPCStatus();
});

async function checkRPCStatus() {
    updateStatus('checking', 'Verificando Monero RPC...');

    try {
        const response = await fetch('/monero/check_rpc_status');
        const data = await response.json();

        if (data.success && data.binary_found) {
            updateStatus('ready', 'Monero RPC Pronto ✓');
        } else {
            updateStatus('error', 'Erro: Binário não encontrado');
        }
    } catch (error) {
        updateStatus('error', `Erro: ${error.message}`);
    }
}

function updateStatus(status, message) {
    statusDot.className = 'status-dot ' + status;
    rpcStatusText.textContent = message;
}

function addLogEntry(message, type = 'info') {
    const entry = document.createElement('div');
    entry.className = `log-entry ${type}`;
    entry.textContent = `[${new Date().toLocaleTimeString()}] ${message}`;
    activityLog.appendChild(entry);
    activityLog.scrollTop = activityLog.scrollHeight;
}

function updateProgress(percent, text, status = '') {
    progressFill.style.width = `${percent}%`;
    progressPercent.textContent = `${Math.round(percent)}%`;
    progressText.textContent = text;

    if (status) {
        progressStatus.textContent = status;
        progressStatus.className = status.includes('✓') ? 'status-badge success' : 'status-badge';
    }
}

// Start derivation
startBtn.addEventListener('click', async () => {
    const seed = document.getElementById('moneroSeed').value.trim();
    const walletMode = document.querySelector('input[name="walletMode"]:checked').value;
    const creationDate = document.getElementById('walletCreationDate').value;
    const accounts = document.getElementById('xmrAccounts').value;
    const subaddresses = parseInt(document.getElementById('xmrSubaddresses').value);

    // Validation
    if (!seed) {
        alert('Por favor, insira a seed Monero');
        return;
    }

    const words = seed.split(/\s+/);
    if (![13, 16, 25].includes(words.length)) {
        alert(`Seed inválida: ${words.length} palavras (esperado 13, 16 ou 25)`);
        return;
    }

    // Show progress section
    progressSection.style.display = 'block';
    resultsSection.style.display = 'none';
    activityLog.innerHTML = '';
    foundAddresses = [];

    // Disable button
    startBtn.disabled = true;
    startBtn.innerHTML = '<i class="ph ph-spinner"></i> Processando...';

    addLogEntry('Iniciando restauração Monero...', 'info');
    updateProgress(5, 'Iniciando...', 'Conectando');

    try {
        await streamMoneroRestore({
            seed_phrase: seed,
            wallet_mode: walletMode,
            creation_date: creationDate || null,
            account_indices: accounts,
            subaddress_count: subaddresses
        });
    } catch (error) {
        addLogEntry(`Erro: ${error.message}`, 'error');
        updateProgress(0, 'Erro na operação', '❌ Falhou');
    } finally {
        startBtn.disabled = false;
        startBtn.innerHTML = '<i class="ph ph-magnifying-glass"></i> Restaurar e Verificar Saldos';
    }
});

async function streamMoneroRestore(params) {
    const response = await fetch('/monero/restore_and_check', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(params)
    });

    if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let progress = 10;

    while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        const chunk = decoder.decode(value, { stream: true });
        const lines = chunk.split('\n');

        for (const line of lines) {
            if (!line.trim()) continue;

            try {
                const msg = JSON.parse(line);
                handleMessage(msg);

                // Update progress
                if (msg.type === 'progress') {
                    progress = Math.min(90, progress + 5);
                    updateProgress(progress, msg.message);
                }
            } catch (e) {
                console.error('Parse error:', line, e);
            }
        }
    }
}

function handleMessage(msg) {
    const { type, message, data, summary } = msg;

    switch (type) {
        case 'start':
            addLogEntry(message, 'info');
            updateProgress(10, message, 'Iniciando');
            break;

        case 'progress':
            addLogEntry(message, 'info');
            break;

        case 'wallet_restored':
            walletAddress.textContent = data.primary_address;
            walletInfo.style.display = 'block';
            addLogEntry(`Carteira restaurada: ${data.primary_address}`, 'success');
            updateProgress(30, 'Carteira restaurada ✓', 'Escaneando');
            break;

        case 'found':
            foundAddresses.push(data);
            addLogEntry(`Endereço com saldo: ${data.balance_xmr} XMR`, 'success');
            addResultCard(data);
            break;

        case 'completed':
            updateProgress(100, `Concluído! ${summary.total_found} endereços encontrados`, '✓ Completo');
            addLogEntry(`Scan completo: ${summary.blocks_scanned} blocos escaneados`, 'success');
            if (summary.total_found > 0) {
                resultsSection.style.display = 'block';
                showSummary(summary);
            }
            break;

        case 'warning':
            addLogEntry(message, 'warning');
            break;

        case 'error':
            addLogEntry(message, 'error');
            updateProgress(0, 'Erro', '❌ Falhou');
            break;
    }
}

function addResultCard(data) {
    const card = document.createElement('div');
    card.className = 'result-card';
    card.innerHTML = `
        <div class="result-header">
            <strong>XMR</strong>
            <span class="balance">${data.balance_xmr.toFixed(12)} XMR</span>
        </div>
        <div class="result-body">
            <div><strong>Endereço:</strong> <code>${data.address}</code></div>
            <div><strong>Conta:</strong> ${data.account_index} | <strong>Índice:</strong> ${data.address_index}</div>
            <div><strong>Path:</strong> <code>${data.derivation_path}</code></div>
        </div>
    `;
    resultsContent.appendChild(card);
}

function showSummary(summary) {
    const summaryCard = document.createElement('div');
    summaryCard.className = 'summary-card';
    summaryCard.innerHTML = `
        <h3>📊 Resumo</h3>
        <div class="summary-stats">
            <div class="stat"><span>Endereços:</span> <strong>${summary.total_found}</strong></div>
            <div class="stat"><span>Total XMR:</span> <strong>${summary.total_balance_xmr.toFixed(12)}</strong></div>
            <div class="stat"><span>Blocos:</span> <strong>${summary.blocks_scanned}</strong></div>
        </div>
    `;
    resultsContent.insertBefore(summaryCard, resultsContent.firstChild);
}

function exportMoneroResults() {
    if (foundAddresses.length === 0) {
        alert('Nenhum resultado para exportar');
        return;
    }

    const headers = ['Network', 'Address', 'Balance_XMR', 'Account', 'Index', 'Path'];
    const rows = foundAddresses.map(addr => [
        'XMR',
        addr.address,
        addr.balance_xmr,
        addr.account_index,
        addr.address_index,
        addr.derivation_path
    ]);

    let csv = headers.join(',') + '\n';
    rows.forEach(row => {
        csv += row.join(',') + '\n';
    });

    saveExportToDownloads(csv, `monero_results_${Date.now()}.csv`, 'text/csv;charset=utf-8;',
        (ok, info) => alert(ok ? `Arquivo salvo em:\n${info}` : `Erro ao salvar: ${info}`));
}

// Salva um export na pasta Downloads via backend. No app desktop (pywebview/WKWebView),
// baixar por Blob/`<a download>` faz a janela NAVEGAR para o conteúdo e substituir o
// painel; por isso gravamos pelo servidor. Fallback por Blob para navegador comum.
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

/**
 * Monero Forensic Tool - Frontend Script
 * ========================================
 * Handles form submission, API communication, and UI updates
 */

// =============================================================================
// State Management
// =============================================================================

const state = {
    currentAnalysisId: null,
    pollInterval: null,
    lastResult: null,
    viewKey: null,
    primaryAddress: null
};

// =============================================================================
// DOM Elements
// =============================================================================

const elements = {
    // Sections
    inputSection: document.getElementById('inputSection'),
    progressSection: document.getElementById('progressSection'),
    resultsSection: document.getElementById('resultsSection'),
    errorSection: document.getElementById('errorSection'),

    // Form elements
    analyzeForm: document.getElementById('analyzeForm'),
    seedInput: document.getElementById('seedInput'),
    restoreHeight: document.getElementById('restoreHeight'),
    walletDate: document.getElementById('walletDate'),
    walletEndDate: document.getElementById('walletEndDate'),
    endHeight: document.getElementById('endHeight'),
    wordCount: document.getElementById('wordCount'),
    analyzeBtn: document.getElementById('analyzeBtn'),

    // Progress elements
    progressBar: document.getElementById('progressBar'),
    progressPercentage: document.getElementById('progressPercentage'),
    progressStage: document.getElementById('progressStage'),
    progressMessage: document.getElementById('progressMessage'),
    currentHeight: document.getElementById('currentHeight'),
    targetHeight: document.getElementById('targetHeight'),
    cancelBtn: document.getElementById('cancelBtn'),

    // Result elements
    primaryAddress: document.getElementById('primaryAddress'),
    totalBalance: document.getElementById('totalBalance'),
    totalBalanceAtomic: document.getElementById('totalBalanceAtomic'),
    unlockedBalance: document.getElementById('unlockedBalance'),
    unlockedBalanceAtomic: document.getElementById('unlockedBalanceAtomic'),
    totalTransactions: document.getElementById('totalTransactions'),
    totalReceived: document.getElementById('totalReceived'),
    totalSent: document.getElementById('totalSent'),
    syncHeight: document.getElementById('syncHeight'),
    txCount: document.getElementById('txCount'),
    transactionsBody: document.getElementById('transactionsBody'),
    nodeUsed: document.getElementById('nodeUsed'),
    analysisTime: document.getElementById('analysisTime'),
    analysisDate: document.getElementById('analysisDate'),

    // Action buttons
    copyReportBtn: document.getElementById('copyReportBtn'),
    downloadReportBtn: document.getElementById('downloadReportBtn'),
    newAnalysisBtn: document.getElementById('newAnalysisBtn'),
    retryBtn: document.getElementById('retryBtn'),

    // Error
    errorMessage: document.getElementById('errorMessage')
};

// =============================================================================
// Monero Block Height Reference Data
// =============================================================================

/**
 * Convert a date to approximate Monero block height.
 * Uses checkpoint-based calculation for accuracy (theoretical 2min/block accumulates error).
 */
function dateToBlockHeight(dateString, isEnd = false) {
    if (!dateString) return 0;

    const targetDate = new Date(dateString);

    // Known checkpoints (more accurate than calculating from genesis)
    const checkpoints = [
        { date: new Date('2014-04-18'), height: 0 },          // Genesis
        { date: new Date('2016-01-01'), height: 930000 },
        { date: new Date('2017-01-01'), height: 1220000 },
        { date: new Date('2018-01-01'), height: 1465000 },
        { date: new Date('2019-01-01'), height: 1730000 },
        { date: new Date('2020-01-01'), height: 1996000 },
        { date: new Date('2021-01-01'), height: 2260000 },
        { date: new Date('2022-01-01'), height: 2524000 },
        { date: new Date('2023-01-01'), height: 2787000 },
        { date: new Date('2024-01-01'), height: 3050000 },
        { date: new Date('2025-01-01'), height: 3313000 },
        { date: new Date('2026-01-01'), height: 3575000 },
        { date: new Date('2026-01-27'), height: 3595000 },    // Current approximate
    ];

    // If date is before Monero launch, return 0
    if (targetDate < checkpoints[0].date) {
        return 0;
    }

    // Find the closest checkpoint before the target date
    let baseCheckpoint = checkpoints[0];
    for (const cp of checkpoints) {
        if (cp.date <= targetDate) {
            baseCheckpoint = cp;
        } else {
            break;
        }
    }

    // Calculate days since base checkpoint
    const diffMs = targetDate.getTime() - baseCheckpoint.date.getTime();
    const diffDays = Math.floor(diffMs / (1000 * 60 * 60 * 24));

    // ~720 blocks per day
    const blocksPerDay = 720;
    let estimatedHeight = baseCheckpoint.height + (diffDays * blocksPerDay);

    // Margem de 2 dias (~1440 blocos). Início: subtrai (não perde blocos).
    // Fim de janela: soma (inclui o dia final inteiro).
    const safetyMargin = 1440;
    estimatedHeight = isEnd
        ? estimatedHeight + safetyMargin
        : Math.max(0, estimatedHeight - safetyMargin);

    console.log(`Date ${dateString} (${isEnd ? 'fim' : 'início'}) -> Height ~${estimatedHeight}`);
    return estimatedHeight;
}

/**
 * Handle wallet date change - auto-update restore height
 */
function handleWalletDateChange() {
    const dateValue = elements.walletDate.value;
    if (dateValue) {
        const height = dateToBlockHeight(dateValue);
        elements.restoreHeight.value = height;
        console.log(`Date ${dateValue} converted to block height: ${height}`);
    }
}

/**
 * Handle end-date change - auto-update end height (inclusive of the end day).
 */
function handleWalletEndDateChange() {
    if (!elements.walletEndDate) return;
    const dateValue = elements.walletEndDate.value;
    if (dateValue) {
        elements.endHeight.value = dateToBlockHeight(dateValue, true);
    }
}

// =============================================================================
// Utility Functions
// =============================================================================

/**
 * Format a number with thousands separators
 */
function formatNumber(num) {
    return num.toLocaleString('pt-BR');
}

/**
 * Format piconero to display string
 */
function formatPiconero(piconero) {
    return `${formatNumber(piconero)} piconero`;
}

/**
 * Truncate a string with ellipsis
 */
function truncate(str, length = 16) {
    if (!str) return '-';
    if (str.length <= length) return str;
    return str.substring(0, length) + '...';
}

/**
 * Show a section and hide others
 */
function showSection(sectionName) {
    const sections = ['inputSection', 'progressSection', 'resultsSection', 'errorSection'];

    sections.forEach(name => {
        const section = elements[name];
        if (section) {
            if (name === sectionName + 'Section') {
                section.classList.remove('hidden');
            } else {
                section.classList.add('hidden');
            }
        }
    });
}

/**
 * Copy text to clipboard
 */
async function copyToClipboard(text) {
    try {
        await navigator.clipboard.writeText(text);
        return true;
    } catch (err) {
        console.error('Failed to copy:', err);
        return false;
    }
}

/**
 * Download JSON as file
 */
function downloadJSON(data, filename) {
    const json = JSON.stringify(data, null, 2);
    saveExportToDownloads(json, filename, 'application/json;charset=utf-8;',
        (ok, info) => alert(ok ? `Relatório salvo em:\n${info}` : `Erro ao salvar: ${info}`));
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

// =============================================================================
// API Functions
// =============================================================================

/**
 * Start analysis
 */
async function startAnalysis(seed, restoreHeight, endHeight) {
    const response = await fetch('/api/analyze', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({
            seed: seed,
            restore_height: restoreHeight,
            end_height: endHeight || 0,
            node: typeof getSelectedNode === 'function' ? getSelectedNode() : ''
        })
    });

    if (!response.ok) {
        const error = await response.json();
        throw new Error(error.error || 'Erro ao iniciar análise');
    }

    return response.json();
}

/**
 * Get analysis status
 */
async function getAnalysisStatus(analysisId) {
    const response = await fetch(`/api/status/${analysisId}`);

    if (!response.ok) {
        const error = await response.json();
        throw new Error(error.error || 'Erro ao obter status');
    }

    return response.json();
}

// =============================================================================
// UI Update Functions
// =============================================================================

/**
 * Update word count display
 */
function updateWordCount() {
    const text = elements.seedInput.value.trim();
    const words = text ? text.split(/\s+/) : [];
    const count = words.length;

    elements.wordCount.textContent = `${count} palavras`;

    if (count === 16 || count === 25) {
        elements.wordCount.classList.add('valid');
        elements.wordCount.classList.remove('invalid');
    } else if (count > 0) {
        elements.wordCount.classList.add('invalid');
        elements.wordCount.classList.remove('valid');
    } else {
        elements.wordCount.classList.remove('valid', 'invalid');
    }
}

/**
 * Update progress display
 */
function updateProgress(status) {
    const progress = status.progress || 0;
    const stage = status.status || 'Processando';
    let message = status.message || '';
    const currentHeight = status.current_height || 0;
    const targetHeight = status.target_height || 0;

    // Handle early_data (address and keys before sync completes)
    if (status.early_data) {
        displayEarlyKeys(status.early_data);
    }

    // Update progress bar
    const progressFill = elements.progressBar.querySelector('.progress-fill');
    progressFill.style.width = `${progress}%`;

    // Update percentage
    elements.progressPercentage.textContent = `${progress}%`;

    // Update stage
    elements.progressStage.textContent = stage.charAt(0).toUpperCase() + stage.slice(1);

    // For sync stage, enhance the message with block counter
    if (stage === 'sync' && currentHeight > 0 && targetHeight > 0) {
        const blocksAnalyzed = currentHeight;
        const blocksRemaining = Math.max(0, targetHeight - currentHeight);
        const percentComplete = ((currentHeight / targetHeight) * 100).toFixed(1);

        // Create enhanced message with block counter
        message = `📊 Varrendo bloco ${formatNumber(currentHeight)} de ${formatNumber(targetHeight)} (${percentComplete}%)`;

        if (blocksRemaining > 0) {
            message += ` • Faltam ${formatNumber(blocksRemaining)} blocos`;
        }
    }

    elements.progressMessage.textContent = message;

    // Update height info (detail section)
    if (currentHeight > 0) {
        elements.currentHeight.textContent = formatNumber(currentHeight);
    }
    if (targetHeight > 0) {
        elements.targetHeight.textContent = formatNumber(targetHeight);
    }
}

/**
 * Display early keys (during progress, before sync completes)
 */
function displayEarlyKeys(data) {
    // Show early keys section in progress area
    let earlyKeysDiv = document.getElementById('earlyKeysDisplay');
    
    if (!earlyKeysDiv) {
        // Create the display element
        earlyKeysDiv = document.createElement('div');
        earlyKeysDiv.id = 'earlyKeysDisplay';
        earlyKeysDiv.className = 'early-keys-display';
        earlyKeysDiv.innerHTML = `
            <div class="early-keys-header">
                <span class="result-icon">🔐</span>
                <h3>Dados Obtidos (Sincronização em progresso...)</h3>
            </div>
            <div class="early-keys-content">
                <div class="key-item">
                    <label>📍 Endereço Principal</label>
                    <div class="key-value address-preview" id="earlyAddress">-</div>
                </div>
                <div class="key-item">
                    <label>🔑 Spend Key (Privada)</label>
                    <div class="key-value" id="earlySpendKeyPrivate">-</div>
                </div>
                <div class="key-item">
                    <label>👁️ View Key (Privada)</label>
                    <div class="key-value" id="earlyViewKeyPrivate">-</div>
                </div>
                <div class="key-item">
                    <label>🔑 Spend Key (Pública)</label>
                    <div class="key-value" id="earlySpendKeyPublic">-</div>
                </div>
                <div class="key-item">
                    <label>👁️ View Key (Pública)</label>
                    <div class="key-value" id="earlyViewKeyPublic">-</div>
                </div>
            </div>
        `;
        
        // Add some inline styles
        earlyKeysDiv.style.cssText = `
            background: linear-gradient(135deg, rgba(255, 102, 0, 0.1), rgba(255, 153, 0, 0.05));
            border: 1px solid rgba(255, 102, 0, 0.3);
            border-radius: 12px;
            padding: 16px;
            margin-top: 16px;
        `;
        
        // Insert after progress details
        const progressDetails = document.getElementById('progressDetails');
        if (progressDetails) {
            progressDetails.parentNode.insertBefore(earlyKeysDiv, progressDetails.nextSibling);
        }
    }
    
    // Update the values (all 4 keys)
    if (data.primary_address) {
        document.getElementById('earlyAddress').textContent = data.primary_address;
        state.primaryAddress = data.primary_address;
    }
    if (data.spend_key_private) {
        document.getElementById('earlySpendKeyPrivate').textContent = data.spend_key_private;
    }
    if (data.view_key_private) {
        document.getElementById('earlyViewKeyPrivate').textContent = data.view_key_private;
        state.viewKey = data.view_key_private;
    }
    if (data.spend_key_public) {
        document.getElementById('earlySpendKeyPublic').textContent = data.spend_key_public || '(derivado do endereço)';
    }
    if (data.view_key_public) {
        document.getElementById('earlyViewKeyPublic').textContent = data.view_key_public || '(derivado do endereço)';
    }
    
    console.log('🔐 Early keys displayed:', data);
}

/**
 * Display results
 */
function displayResults(result) {
    state.lastResult = result;

    // Address
    elements.primaryAddress.textContent = result.endereco_principal || '-';

    // Balances
    elements.totalBalance.textContent = result.saldo?.xmr || '0.000000000000';
    elements.totalBalanceAtomic.textContent = formatPiconero(result.saldo?.atomico || 0);
    elements.unlockedBalance.textContent = result.saldo_desbloqueado?.xmr || '0.000000000000';
    elements.unlockedBalanceAtomic.textContent = formatPiconero(result.saldo_desbloqueado?.atomico || 0);

    // Stats
    elements.totalTransactions.textContent = result.total_transacoes || 0;

    // Count in/out transactions
    const transactions = result.transacoes || [];
    const inCount = transactions.filter(tx => tx.tipo === 'in').length;
    const outCount = transactions.filter(tx => tx.tipo === 'out').length;

    elements.totalReceived.textContent = inCount;
    elements.totalSent.textContent = outCount;
    elements.syncHeight.textContent = formatNumber(result.altura_sync || 0);
    elements.txCount.textContent = `${transactions.length} transações`;

    // Store keys for explorer links
    if (result.chaves) {
        state.viewKey = result.chaves.view_key_private || null;
    }
    state.primaryAddress = result.endereco_principal || null;

    // Render transactions table
    renderTransactionsTable(transactions);

    // Meta info
    elements.nodeUsed.textContent = result.node_utilizado || '-';
    elements.analysisTime.textContent = `${result.tempo_analise_segundos || 0}s`;
    elements.analysisDate.textContent = result.data_analise || '-';

    // Cryptographic keys (if available)
    const keysCard = document.getElementById('keysCard');
    if (result.chaves) {
        document.getElementById('spendKeyPrivate').textContent = result.chaves.spend_key_private || '-';
        document.getElementById('viewKeyPrivate').textContent = result.chaves.view_key_private || '-';
        document.getElementById('spendKeyPublic').textContent = result.chaves.spend_key_public || '-';
        document.getElementById('viewKeyPublic').textContent = result.chaves.view_key_public || '-';
        keysCard.style.display = 'block';
    } else {
        keysCard.style.display = 'none';
    }

    showSection('results');
}

/**
 * Render transactions table with explorer links
 */
function renderTransactionsTable(transactions) {
    if (!transactions || transactions.length === 0) {
        elements.transactionsBody.innerHTML = `
            <tr class="empty-row">
                <td colspan="7">Nenhuma transação encontrada</td>
            </tr>
        `;
        return;
    }

    const rows = transactions.map(tx => {
        const typeClass = tx.tipo || 'unknown';
        const typeLabel = tx.tipo?.toUpperCase() || '-';

        // Create explorer link with view key
        let txLink = tx.txid ? `<span class="txid" title="${tx.txid}">${truncate(tx.txid, 12)}</span>` : '-';

        if (tx.txid && state.viewKey && state.primaryAddress) {
            // XMRChain.net tx prove URL format:
            // https://xmrchain.net/prove/<txhash>/<address>/<viewkey>
            const explorerUrl = `https://xmrchain.net/prove/${tx.txid}/${state.primaryAddress}/${state.viewKey}`;
            txLink = `<a href="${explorerUrl}" target="_blank" class="tx-link" title="Verificar no XMRChain\n${tx.txid}">🔗 ${truncate(tx.txid, 10)}</a>`;
        }

        return `
            <tr>
                <td><span class="tx-type ${typeClass}">${typeLabel}</span></td>
                <td>${tx.data || '-'}</td>
                <td>${tx.valor_xmr || '0'}</td>
                <td class="txid-cell">${txLink}</td>
                <td>${formatNumber(tx.altura_bloco || 0)}</td>
                <td>${tx.confirmacoes || 0}</td>
            </tr>
        `;
    }).join('');

    elements.transactionsBody.innerHTML = rows;
}

/**
 * Display error
 */
function displayError(message) {
    elements.errorMessage.textContent = message;
    showSection('error');
}

/**
 * Reset form to initial state
 */
function resetForm() {
    // Stop polling if active
    if (state.pollInterval) {
        clearInterval(state.pollInterval);
        state.pollInterval = null;
    }

    state.currentAnalysisId = null;
    state.lastResult = null;

    // Reset form
    elements.analyzeForm.reset();
    updateWordCount();

    // Reset progress
    const progressFill = elements.progressBar.querySelector('.progress-fill');
    progressFill.style.width = '0%';
    elements.progressPercentage.textContent = '0%';
    elements.currentHeight.textContent = '-';
    elements.targetHeight.textContent = '-';

    // Show input section
    showSection('input');

    // Re-enable form
    elements.analyzeBtn.disabled = false;
    elements.analyzeBtn.classList.remove('loading');
}

// =============================================================================
// Event Handlers
// =============================================================================

/**
 * Handle form submission
 */
async function handleSubmit(event) {
    event.preventDefault();

    const seed = elements.seedInput.value.trim();
    const restoreHeight = parseInt(elements.restoreHeight.value) || 0;
    const endHeight = elements.endHeight ? (parseInt(elements.endHeight.value) || 0) : 0;

    // Validate seed (16 or 25 words)
    const words = seed.split(/\s+/);
    if (words.length !== 16 && words.length !== 25) {
        displayError(`A seed deve ter 16 ou 25 palavras. Você inseriu ${words.length}.`);
        return;
    }

    // Valida a janela temporal (fim deve ser posterior ao início).
    if (endHeight && restoreHeight && endHeight <= restoreHeight) {
        displayError('A data/altura final deve ser posterior à inicial.');
        return;
    }

    // Disable form and show loading
    elements.analyzeBtn.disabled = true;
    elements.analyzeBtn.classList.add('loading');

    try {
        // Start analysis
        const response = await startAnalysis(seed, restoreHeight, endHeight);
        state.currentAnalysisId = response.analysis_id;

        // Show progress section
        showSection('progress');

        // Start polling for status
        startStatusPolling();

    } catch (error) {
        displayError(error.message);
        elements.analyzeBtn.disabled = false;
        elements.analyzeBtn.classList.remove('loading');
    }
}

/**
 * Start polling for analysis status
 */
function startStatusPolling() {
    // Clear any existing interval
    if (state.pollInterval) {
        clearInterval(state.pollInterval);
    }

    // Poll every 2 seconds
    state.pollInterval = setInterval(async () => {
        if (!state.currentAnalysisId) {
            clearInterval(state.pollInterval);
            return;
        }

        try {
            const status = await getAnalysisStatus(state.currentAnalysisId);

            updateProgress(status);

            // Check if completed
            if (status.status === 'completed' && status.result) {
                clearInterval(state.pollInterval);
                state.pollInterval = null;
                displayResults(status.result);
            }

            // Check if error
            if (status.status === 'error') {
                clearInterval(state.pollInterval);
                state.pollInterval = null;
                displayError(status.error || 'Erro desconhecido durante a análise');
            }

        } catch (error) {
            console.error('Error polling status:', error);
            // Don't stop polling on transient errors
        }

    }, 2000);
}

/**
 * Handle height helper button clicks
 */
function handleHeightButton(event) {
    const height = event.target.dataset.height;
    if (height !== undefined) {
        elements.restoreHeight.value = height;
    }
}

/**
 * Handle copy address button
 */
function handleCopyAddress(event) {
    const targetId = event.target.dataset.copy;
    const element = document.getElementById(targetId);
    if (element) {
        copyToClipboard(element.textContent);

        // Visual feedback
        const originalText = event.target.textContent;
        event.target.textContent = '✓';
        setTimeout(() => {
            event.target.textContent = originalText;
        }, 1000);
    }
}

/**
 * Handle copy report button
 */
function handleCopyReport() {
    if (state.lastResult) {
        copyToClipboard(JSON.stringify(state.lastResult, null, 2));

        // Visual feedback
        const originalText = elements.copyReportBtn.innerHTML;
        elements.copyReportBtn.innerHTML = '✓ Copiado';
        setTimeout(() => {
            elements.copyReportBtn.innerHTML = originalText;
        }, 2000);
    }
}

/**
 * Handle download report button
 */
function handleDownloadReport() {
    if (state.lastResult) {
        const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
        const filename = `monero_report_${timestamp}.json`;
        downloadJSON(state.lastResult, filename);
    }
}

// =============================================================================
// Initialize
// =============================================================================

function init() {
    // Form events
    elements.analyzeForm.addEventListener('submit', handleSubmit);
    elements.seedInput.addEventListener('input', updateWordCount);

    // Wallet date change - convert to block height
    if (elements.walletDate) {
        elements.walletDate.addEventListener('change', handleWalletDateChange);
    }
    // End-of-window date change - convert to end block height
    if (elements.walletEndDate) {
        elements.walletEndDate.addEventListener('change', handleWalletEndDateChange);
    }

    // Height helper buttons
    document.querySelectorAll('.btn-height').forEach(btn => {
        btn.addEventListener('click', handleHeightButton);
    });

    // Cancel button
    elements.cancelBtn.addEventListener('click', resetForm);

    // Result action buttons
    elements.copyReportBtn.addEventListener('click', handleCopyReport);
    elements.downloadReportBtn.addEventListener('click', handleDownloadReport);
    elements.newAnalysisBtn.addEventListener('click', resetForm);

    // Retry button
    elements.retryBtn.addEventListener('click', resetForm);

    // Copy address buttons
    document.querySelectorAll('.btn-copy').forEach(btn => {
        btn.addEventListener('click', handleCopyAddress);
    });

    // Initialize word count
    updateWordCount();

    console.log('Monero Forensic Tool initialized');
}

// Run initialization when DOM is ready
document.addEventListener('DOMContentLoaded', init);


// =============================================================================
// Node Selection Panel
// =============================================================================

let selectedNode = ''; // Empty = automatic

/**
 * Toggle between auto and manual node selection
 */
function toggleNodeMode() {
    const mode = document.querySelector('input[name="nodeMode"]:checked').value;
    const manualSection = document.getElementById('nodeManualSection');
    
    if (mode === 'manual') {
        manualSection.classList.remove('hidden');
        // Auto-test nodes when switching to manual
        testNodes();
    } else {
        manualSection.classList.add('hidden');
        selectedNode = '';
    }
}

/**
 * Test all nodes and display results
 */
async function testNodes() {
    const nodeList = document.getElementById('nodeList');
    const testBtn = document.getElementById('testNodesBtn');
    
    testBtn.disabled = true;
    testBtn.textContent = '⏳ Testando...';
    nodeList.innerHTML = '<div class="node-loading">⏳ Testando latência dos nós...</div>';
    
    try {
        const response = await fetch('/api/test_nodes');
        const data = await response.json();
        
        if (data.error) {
            nodeList.innerHTML = `<div class="node-loading">❌ Erro: ${data.error}</div>`;
            return;
        }
        
        nodeList.innerHTML = '';
        
        data.nodes.forEach((node, index) => {
            const item = document.createElement('div');
            item.className = `node-item ${node.online ? '' : 'offline'}`;
            if (index === 0 && node.online) {
                item.classList.add('selected');
                selectedNode = node.node;
            }
            
            // Status icon
            const statusIcon = node.online ? '🟢' : '🔴';
            
            // Latency class
            let latencyClass = 'slow';
            let latencyText = 'Offline';
            if (node.online && node.latency_ms !== null) {
                if (node.latency_ms < 100) latencyClass = 'fast';
                else if (node.latency_ms < 300) latencyClass = 'medium';
                latencyText = `${node.latency_ms}ms`;
            }
            
            // Height
            const heightText = node.height > 0 ? `H: ${node.height.toLocaleString()}` : '';
            
            item.innerHTML = `
                <span class="node-status">${statusIcon}</span>
                <span class="node-name">${node.node}</span>
                <span class="node-latency ${latencyClass}">${latencyText}</span>
                <span class="node-height">${heightText}</span>
            `;
            
            if (node.online) {
                item.onclick = () => selectNode(node.node, item);
            }
            
            nodeList.appendChild(item);
        });
        
    } catch (err) {
        nodeList.innerHTML = `<div class="node-loading">❌ Erro de conexão: ${err.message}</div>`;
    } finally {
        testBtn.disabled = false;
        testBtn.textContent = '🔄 Testar Nós';
    }
}

/**
 * Select a specific node
 */
function selectNode(node, element) {
    // Remove selection from all
    document.querySelectorAll('.node-item').forEach(el => el.classList.remove('selected'));
    // Select this one
    element.classList.add('selected');
    selectedNode = node;
    // Clear custom input
    document.getElementById('customNode').value = '';
}

/**
 * Get the selected node (auto or manual)
 */
function getSelectedNode() {
    const mode = document.querySelector('input[name="nodeMode"]:checked').value;
    if (mode === 'auto') return '';
    
    // Check custom node first
    const customNode = document.getElementById('customNode').value.trim();
    if (customNode) return customNode;
    
    return selectedNode;
}

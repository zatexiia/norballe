// Auto-dismiss flash messages
document.querySelectorAll('.flash').forEach(el => {
  setTimeout(() => {
    el.style.opacity = '0'; el.style.transition = 'opacity 0.5s';
    setTimeout(() => el.remove(), 500);
  }, 4000);
});

document.addEventListener('click', e => {
  if (e.target.classList.contains('stat-input-sm') ||
      e.target.classList.contains('stat-input')) e.target.select();
});

// =====================================================
// SCOREBOOK — état des at-bats
// =====================================================

const atBats = {};   // { "player_id": ["1B", "OUT", "TC", ...] }
const lineups = { home: [], away: [] };  // joueurs dans l'alignement
let activeCell = null;

// TC et HR comptent comme "point marqué"
const COUNTS_AS_AB  = new Set(['1B', '2B', '3B', 'HR', 'OUT', 'K', 'R1', 'R2', 'R3', 'RM', 'VOL']);
const COUNTS_AS_RUN = new Set(['TC', 'HR']);

// ─── Init (page d'édition : charger les at_bats existants) ───────────────────

function initAtBats(data) {
  Object.assign(atBats, data);
  document.querySelectorAll('.ab-cell').forEach(cell => {
    const pid    = cell.dataset.player;
    const seq    = parseInt(cell.dataset.seq, 10);
    const result = (atBats[pid] || [])[seq] || '';
    if (result) applyResult(cell, result);
  });
  document.querySelectorAll('tr[data-player-id]').forEach(row => {
    updatePlayerStats(row.dataset.playerId);
  });
  // Recalc team scores (edit mode: determine sides from tbody)
  ['home', 'away'].forEach(side => updateTeamScore(side));
}

// ─── Affichage d'une cellule ──────────────────────────────────────────────────

function applyResult(cell, result) {
  cell.dataset.result = result;
  const label = cell.querySelector('.ab-label');
  if (label) label.textContent = result || '–';
}

// ─── Picker popup ─────────────────────────────────────────────────────────────

function openPicker(cell, event) {
  event.stopPropagation();
  const picker = document.getElementById('ab-picker');
  if (!picker) return;
  if (activeCell === cell && picker.style.display !== 'none') { hidePicker(); return; }
  activeCell = cell;
  cell.focus();

  const rect = cell.getBoundingClientRect();
  const sy   = window.scrollY || document.documentElement.scrollTop;
  const sx   = window.scrollX || document.documentElement.scrollLeft;
  picker.style.display = 'block';

  let left = rect.left + sx - 8;
  const pw = picker.offsetWidth || 240;
  if (left + pw > window.innerWidth + sx - 8) left = window.innerWidth + sx - pw - 8;
  picker.style.left = Math.max(8, left) + 'px';
  picker.style.top  = (rect.bottom + sy + 4) + 'px';
}

function hidePicker() {
  const picker = document.getElementById('ab-picker');
  if (picker) picker.style.display = 'none';
  activeCell = null;
}

function pickResult(result) {
  if (!activeCell) return;
  const pid = activeCell.dataset.player;
  const seq = parseInt(activeCell.dataset.seq, 10);
  if (!atBats[pid]) atBats[pid] = [];
  while (atBats[pid].length <= seq) atBats[pid].push('');
  atBats[pid][seq] = result;
  applyResult(activeCell, result);
  updatePlayerStats(pid);
  updateTeamScoreForPlayer(pid);
  hidePicker();
}

// Raccourcis clavier dans une cellule
function cellKeydown(cell, event) {
  const map = {
    '1':'1B', '2':'2B', '3':'3B',
    'h':'HR', 'H':'HR',
    't':'TC', 'T':'TC',
    'q':'R1', 'Q':'R1',
    'w':'R2', 'W':'R2',
    'e':'R3', 'E':'R3',
    'r':'RM', 'R':'RM',
  };
  if (event.key === 'Escape')  { hidePicker(); return; }
  if (event.key === 'Delete' || event.key === 'Backspace') {
    event.preventDefault(); activeCell = cell; pickResult(''); return;
  }
  if (map[event.key]) {
    event.preventDefault(); activeCell = cell; pickResult(map[event.key]); return;
  }
  // Navigation fléchée
  if (['ArrowRight','ArrowLeft','ArrowDown','ArrowUp'].includes(event.key)) {
    event.preventDefault();
    const row   = cell.closest('tr');
    const cells = Array.from(row.querySelectorAll('.ab-cell'));
    const idx   = cells.indexOf(cell);
    let next    = null;
    if (event.key === 'ArrowRight' && idx < cells.length - 1) next = cells[idx + 1];
    if (event.key === 'ArrowLeft'  && idx > 0)               next = cells[idx - 1];
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      const tbody   = cell.closest('tbody');
      const rows    = tbody ? Array.from(tbody.querySelectorAll('tr')) : [];
      const rowIdx  = rows.indexOf(row);
      const delta   = event.key === 'ArrowDown' ? 1 : -1;
      const nextRow = rows[rowIdx + delta];
      if (nextRow) { const nc = nextRow.querySelectorAll('.ab-cell'); if (nc[idx]) next = nc[idx]; }
    }
    if (next) { hidePicker(); next.focus(); }
  }
}

document.addEventListener('click', e => {
  const picker = document.getElementById('ab-picker');
  if (picker && picker.style.display !== 'none' &&
      !picker.contains(e.target) && !e.target.closest('.ab-cell')) hidePicker();
});

// ─── Calcul des stats par joueur ──────────────────────────────────────────────

function updatePlayerStats(pid) {
  const results = (atBats[pid] || []).filter(r => r);
  const ab  = results.filter(r => COUNTS_AS_AB.has(r)).length;
  const h   = results.filter(r => ['1B','2B','3B','HR'].includes(r)).length;
  const hr  = results.filter(r => r === 'HR').length;
  const tc  = results.filter(r => r === 'TC').length;
  const avg = ab > 0 ? (h / ab).toFixed(3).replace(/^0\./, '.') : '.000';

  const set = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
  set(`ab-${pid}`, ab);
  set(`h-${pid}`,  h);
  set(`hr-${pid}`, hr);
  set(`tc-${pid}`, tc);
  set(`avg-${pid}`, avg);
}

// ─── Score de l'équipe (TC + HR) ─────────────────────────────────────────────

function updateTeamScoreForPlayer(pid) {
  for (const side of ['home', 'away']) {
    const tbody = document.getElementById(`tbody-${side}`);
    if (tbody && tbody.querySelector(`tr[data-player-id="${pid}"]`)) {
      updateTeamScore(side); return;
    }
  }
}

function updateTeamScore(side) {
  const tbody = document.getElementById(`tbody-${side}`);
  if (!tbody) return;
  let score = 0;
  tbody.querySelectorAll('tr[data-player-id]').forEach(row => {
    const pid = row.dataset.playerId;
    score += (atBats[pid] || []).filter(r => COUNTS_AS_RUN.has(r)).length;
  });
  const disp = document.getElementById(`score-display-${side}`);
  if (disp) disp.textContent = score;
  const field = document.getElementById(`score-field-${side}`);
  if (field) field.value = score;
}

// ─── Sérialisation avant submit ───────────────────────────────────────────────

document.querySelectorAll('.scorebook-form').forEach(form => {
  form.addEventListener('submit', () => {
    // Nettoyage des at_bats (enlever les trailing empty)
    const cleaned = {};
    for (const [pid, results] of Object.entries(atBats)) {
      const clean = [...results];
      while (clean.length && !clean[clean.length - 1]) clean.pop();
      if (clean.length) cleaned[pid] = clean;
    }
    const field = document.getElementById('at-bats-json');
    if (field) field.value = JSON.stringify(cleaned);

    // Recalcul final des scores (au cas où)
    ['home','away'].forEach(side => updateTeamScore(side));
  });
});

// ─── Inning total (page d'édition) ───────────────────────────────────────────

function updateInningTotal(side) {
  let total = 0;
  document.querySelectorAll(`.inning-score-input[data-side="${side}"]`).forEach(input => {
    const box = input.closest('.inning-box');
    if (!box || box.style.display !== 'none') total += parseInt(input.value || 0, 10);
  });
  const el = document.getElementById(`total-${side}`);
  if (el) el.textContent = total;
}

// =====================================================
// DRAG & DROP — sélection des joueurs
// =====================================================

let dragData = null;

function startDrag(event) {
  const chip = event.currentTarget;
  dragData = {
    playerId:   chip.dataset.playerId,
    playerName: chip.dataset.playerName,
    playerNum:  chip.dataset.playerNum || '',
    isSub:      chip.dataset.isSub === 'true',
  };
  event.dataTransfer.effectAllowed = 'copy';
  chip.classList.add('dragging');
  setTimeout(() => chip.classList.remove('dragging'), 0);
}

function allowDrop(event) {
  event.preventDefault();
  event.dataTransfer.dropEffect = 'copy';
  event.currentTarget.classList.add('drag-over');
}

function leaveDrop(event) {
  event.currentTarget.classList.remove('drag-over');
}

function dropPlayer(event, side) {
  event.preventDefault();
  event.currentTarget.classList.remove('drag-over');
  if (!dragData) return;

  // Éviter le doublon (même joueur dans la même équipe)
  if (lineups[side].find(p => p.playerId === dragData.playerId)) return;
  // Éviter le doublon dans l'autre équipe aussi
  const otherSide = side === 'home' ? 'away' : 'home';
  if (lineups[otherSide].find(p => p.playerId === dragData.playerId)) {
    // Retire de l'autre side avant d'ajouter ici
    removePlayer(otherSide, dragData.playerId);
  }

  lineups[side].push({ ...dragData });
  addToLineupZone(side, dragData);
  addScoreBookRow(side, dragData);
  updateHint(side);
  dragData = null;
}

function addToLineupZone(side, data) {
  const zone = document.getElementById(`lineup-${side}`);
  const hint = document.getElementById(`hint-${side}`);
  if (hint) hint.style.display = 'none';

  const chip = document.createElement('div');
  chip.className = 'lineup-chip' + (data.isSub ? ' lineup-chip-sub' : '');
  chip.dataset.playerId = data.playerId;
  chip.innerHTML =
    (data.playerNum ? `<strong>#${data.playerNum}</strong>&nbsp;` : '') +
    `<span>${data.playerName}</span>` +
    (data.isSub ? ' <span class="chip-sub-tag">SUB</span>' : '') +
    `<button type="button" class="remove-chip-btn" onclick="removePlayer('${side}','${data.playerId}')">✕</button>`;
  zone.appendChild(chip);
}

// Crée le SVG du diamant
function makeDiamondSVG() {
  return `<svg viewBox="0 0 40 40" class="diamond-svg" aria-hidden="true">
    <line class="seg seg-hp-1b" x1="20" y1="35" x2="35" y2="20"/>
    <line class="seg seg-1b-2b" x1="35" y1="20" x2="20" y2="5"/>
    <line class="seg seg-2b-3b" x1="20" y1="5"  x2="5"  y2="20"/>
    <line class="seg seg-3b-hp" x1="5"  y1="20" x2="20" y2="35"/>
    <circle class="base-dot" cx="20" cy="35" r="2.5"/>
    <circle class="base-dot" cx="35" cy="20" r="2.5"/>
    <circle class="base-dot" cx="20" cy="5"  r="2.5"/>
    <circle class="base-dot" cx="5"  cy="20" r="2.5"/>
  </svg>`;
}

function addScoreBookRow(side, data) {
  const tbody    = document.getElementById(`tbody-${side}`);
  const emptyDiv = document.getElementById(`scorebook-empty-${side}`);
  const tableWrap = document.getElementById(`scorebook-table-wrap-${side}`);
  if (emptyDiv)   emptyDiv.style.display   = 'none';
  if (tableWrap)  tableWrap.style.display  = '';

  if (!atBats[data.playerId]) atBats[data.playerId] = [];

  const row = document.createElement('tr');
  row.dataset.playerId = data.playerId;
  row.id = `row-${data.playerId}`;

  let cells = `<td class="player-name-cell">
    ${data.playerNum ? `<strong>#${data.playerNum}</strong> ` : ''}${data.playerName}
    ${data.isSub ? '<span class="sub-badge-sm">SUB</span>' : ''}
  </td>`;

  for (let i = 0; i < 8; i++) {
    cells += `<td class="ab-cell-wrap">
      <div class="ab-cell" data-result="" data-player="${data.playerId}" data-seq="${i}"
           tabindex="0"
           onclick="openPicker(this,event)"
           onkeydown="cellKeydown(this,event)">
        ${makeDiamondSVG()}
        <span class="ab-label">–</span>
      </div>
    </td>`;
  }

  cells += `<td class="stat-computed" id="ab-${data.playerId}">0</td>`;
  cells += `<td class="stat-computed tc-cell" id="tc-${data.playerId}">0</td>`;
  cells += `<td class="stat-computed" id="hr-${data.playerId}">0</td>`;
  cells += `<td class="stat-computed" id="h-${data.playerId}">0</td>`;
  cells += `<td class="stat-computed avg-cell" id="avg-${data.playerId}">.000</td>`;

  row.innerHTML = cells;
  tbody.appendChild(row);
}

function removePlayer(side, playerId) {
  lineups[side] = lineups[side].filter(p => p.playerId !== playerId);

  // Retire la chip du lineup
  const zone = document.getElementById(`lineup-${side}`);
  if (zone) { const c = zone.querySelector(`[data-player-id="${playerId}"]`); if (c) c.remove(); }

  // Retire la ligne du scorebook
  const row = document.getElementById(`row-${playerId}`);
  if (row) row.remove();

  // Retire les at_bats
  delete atBats[playerId];

  // Gestion de la visibilité du tableau vide
  const tbody    = document.getElementById(`tbody-${side}`);
  const emptyDiv = document.getElementById(`scorebook-empty-${side}`);
  const tableWrap = document.getElementById(`scorebook-table-wrap-${side}`);
  if (tbody && tbody.children.length === 0) {
    if (emptyDiv)  emptyDiv.style.display  = 'flex';
    if (tableWrap) tableWrap.style.display = 'none';
  }

  updateHint(side);
  updateTeamScore(side);
}

function updateHint(side) {
  const hint = document.getElementById(`hint-${side}`);
  if (hint) hint.style.display = lineups[side].length > 0 ? 'none' : 'flex';
}

function toggleSubs(side) {
  const pool   = document.getElementById(`subs-pool-${side}`);
  const toggle = document.getElementById(`subs-toggle-${side}`);
  if (!pool) return;
  const open = pool.style.display === 'none';
  pool.style.display  = open ? '' : 'none';
  if (toggle) toggle.textContent = toggle.textContent.replace(open ? '↓' : '↑', open ? '↑' : '↓');
}

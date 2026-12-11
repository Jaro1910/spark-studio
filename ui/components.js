
const Panels = {};

function registerPanel(tabKey, handlers) {
  Panels[tabKey] = handlers;
}

function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function toast(message, kind = 'info') {
  const root = document.getElementById('toast-root');
  const el = document.createElement('div');
  el.className = `toast toast--${kind}`;
  el.textContent = message;
  root.appendChild(el);
  setTimeout(() => el.remove(), 6000);
}

function toastError(err) {
  toast(err && err.message ? err.message : String(err), 'error');
}

function setBusy(button, busy, busyLabel = 'Czekaj…') {
  if (busy) {
    button.dataset.originalLabel = button.dataset.originalLabel || button.textContent;
    button.textContent = busyLabel;
    button.disabled = true;
  } else {
    button.textContent = button.dataset.originalLabel || button.textContent;
    button.disabled = false;
  }
}

function renderFieldGrid(fields) {
  const grid = document.createElement('div');
  grid.className = 'field-grid';
  for (const f of fields) {
    const wrap = document.createElement('div');
    wrap.className = 'field';
    if (f.type === 'checkbox') {
      wrap.innerHTML = `
        <div class="checkbox-row">
          <input type="checkbox" id="f-${f.key}" ${f.value ? 'checked' : ''}>
          <label for="f-${f.key}">${escapeHtml(f.label)}</label>
        </div>
        ${f.hint ? `<span class="field-hint">${escapeHtml(f.hint)}</span>` : ''}`;
    } else if (f.type === 'select') {
      const opts = (f.options || []).map(o => {
        const val = typeof o === 'object' ? o.value : o;
        const label = typeof o === 'object' ? o.label : o;
        const sel = String(val) === String(f.value) ? 'selected' : '';
        return `<option value="${escapeHtml(val)}" ${sel}>${escapeHtml(label)}</option>`;
      }).join('');
      wrap.innerHTML = `
        <label for="f-${f.key}">${escapeHtml(f.label)}</label>
        <select id="f-${f.key}">${opts}</select>
        ${f.hint ? `<span class="field-hint">${escapeHtml(f.hint)}</span>` : ''}`;
    } else if (f.type === 'textarea') {
      wrap.innerHTML = `
        <label for="f-${f.key}">${escapeHtml(f.label)}</label>
        <textarea id="f-${f.key}">${escapeHtml(f.value ?? '')}</textarea>
        ${f.hint ? `<span class="field-hint">${escapeHtml(f.hint)}</span>` : ''}`;
    } else {
      const type = f.type === 'number' ? 'number' : 'text';
      const step = f.step !== undefined ? `step="${f.step}"` : '';
      wrap.innerHTML = `
        <label for="f-${f.key}">${escapeHtml(f.label)}</label>
        <input type="${type}" id="f-${f.key}" value="${escapeHtml(f.value ?? '')}" ${step}>
        ${f.hint ? `<span class="field-hint">${escapeHtml(f.hint)}</span>` : ''}`;
    }
    wrap.dataset.fieldKey = f.key;
    wrap.dataset.fieldType = f.type;
    grid.appendChild(wrap);
  }
  return grid;
}

function readFieldGrid(grid) {
  const out = {};
  for (const wrap of grid.querySelectorAll('[data-field-key]')) {
    const key = wrap.dataset.fieldKey;
    const type = wrap.dataset.fieldType;
    const input = wrap.querySelector('input, select, textarea');
    if (type === 'checkbox') {
      out[key] = input.checked;
    } else if (type === 'number') {
      out[key] = input.value === '' ? null : Number(input.value);
    } else {
      out[key] = input.value;
    }
  }
  return out;
}

function statusTag(status) {
  const map = { running: 'running', done: 'ok', failed: 'error' };
  const label = { running: 'w toku', done: 'gotowe', failed: 'błąd' }[status] || status;
  return `<span class="tag tag--${map[status] || 'warn'}">${escapeHtml(label)}</span>`;
}

function formatBytes(n) {
  if (n === null || n === undefined) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function formatTime(epochSeconds) {
  if (!epochSeconds) return '—';
  return new Date(epochSeconds * 1000).toLocaleTimeString('pl-PL');
}

function pollJobUntilDone(jobId, onUpdate) {
  return new Promise((resolve, reject) => {
    const interval = setInterval(async () => {
      try {
        const current = await Api.jobStatus(jobId);
        if (onUpdate) onUpdate(current);
        if (current.status !== 'running') {
          clearInterval(interval);
          resolve(current);
        }
      } catch (err) {
        clearInterval(interval);
        reject(err);
      }
    }, 3000);
  });
}

async function runPhaseAndPoll(phase, podcastId, extra, onUpdate) {
  const job = await Api.runPhase(phase, podcastId, extra);
  if (onUpdate) onUpdate(job);
  if (job.status !== 'running') return job;
  return pollJobUntilDone(job.job_id, onUpdate);
}

async function resumeRunningPhaseJob(phase, podcastId, onUpdate) {
  if (!podcastId) return null;
  let jobs;
  try {
    jobs = await Api.jobs(podcastId);
  } catch {
    return null;
  }
  const latest = jobs.find(j => j.phase === phase);
  if (!latest || latest.status !== 'running') return null;

  if (onUpdate) onUpdate(latest);
  return pollJobUntilDone(latest.job_id, onUpdate);
}

async function runRangeAndPoll(podcastId, fromPhase, toPhase, onUpdate) {
  const rangeJob = await Api.runRange(podcastId, fromPhase, toPhase);
  if (onUpdate) onUpdate(rangeJob);
  if (rangeJob.status !== 'running') return rangeJob;

  return new Promise((resolve, reject) => {
    const interval = setInterval(async () => {
      try {
        const current = await Api.rangeStatus(rangeJob.range_job_id);
        if (onUpdate) onUpdate(current);
        if (current.status !== 'running') {
          clearInterval(interval);
          resolve(current);
        }
      } catch (err) {
        clearInterval(interval);
        reject(err);
      }
    }, 3000);
  });
}

function makeCard(title) {
  const card = document.createElement('div');
  card.className = 'card';
  const h = document.createElement('div');
  h.className = 'card__title';
  h.innerHTML = `<span>${escapeHtml(title)}</span>`;
  card.appendChild(h);
  return card;
}

function makeLogBox(id) {
  const log = document.createElement('div');
  log.className = 'log-box';
  log.id = id;
  log.style.display = 'none';
  return log;
}

async function updateLogBox(logBox, job) {
  if (!job || !job.job_id) {
    logBox.style.display = 'none';
    return;
  }
  try {
    const text = await Api.jobLog(job.job_id);
    logBox.textContent = text;
    logBox.style.display = text ? 'block' : 'none';
    logBox.scrollTop = logBox.scrollHeight;
  } catch {
  }
}
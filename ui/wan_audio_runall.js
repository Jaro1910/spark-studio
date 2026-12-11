
function buildWanAudioRunAllCard(container, getEpisodeId, { idPrefix = 'runall' } = {}) {
  const card = makeCard('Generuj całą rolkę (W1 → W7)');
  card.appendChild(Object.assign(document.createElement('div'), {
    className: 'field-hint',
    textContent: 'Odpala cały pipeline jednym jobem. Fazy, które mają już wynik '
      + 'na dysku, są pomijane — więc to jest też przycisk "dokończ, co zostało". '
      + 'Kandydat: pusty = zatwierdzeni z karty R1, a jeśli nikt nie jest '
      + 'zatwierdzony, orkiestrator bierze pierwszego i odnotowuje to w logu.',
  }));

  const row = document.createElement('div');
  row.className = 'btn-row';
  row.innerHTML = `
    <select id="${idPrefix}-candidate"><option value="">kandydat: auto</option></select>
    <select id="${idPrefix}-assembly">
      <option value="full">montaż: gotowa rolka</option>
      <option value="scenes">montaż: same segmenty scen</option>
      <option value="both">montaż: segmenty + całość</option>
    </select>
    <button class="btn btn--primary" id="${idPrefix}-run">Generuj całą rolkę</button>
    <span id="${idPrefix}-status"></span>`;
  card.appendChild(row);

  const rangeRow = document.createElement('div');
  rangeRow.className = 'btn-row';
  const phases = ['W1', 'W3', 'W4', 'W5', 'W6', 'W7'];
  const opts = (sel) => phases.map(p =>
    `<option value="${p}"${p === sel ? ' selected' : ''}>${p}</option>`).join('');
  rangeRow.innerHTML = `
    <label>od <select id="${idPrefix}-from">${opts('W1')}</select></label>
    <label>do <select id="${idPrefix}-to">${opts('W7')}</select></label>`;
  card.appendChild(rangeRow);
  card.appendChild(Object.assign(document.createElement('div'), {
    className: 'field-hint',
    textContent: 'Zakres faz przydaje się przy poprawkach — np. od R4 do R7 po '
      + 'zmianie głosu, albo od R6 po zmianie parametrów WAN.',
  }));

  const log = makeLogBox(`${idPrefix}-log`);
  card.appendChild(log);
  container.appendChild(card);

  const candidateSelect = document.getElementById(`${idPrefix}-candidate`);
  const runButton = document.getElementById(`${idPrefix}-run`);
  const statusSpan = document.getElementById(`${idPrefix}-status`);

  async function refreshCandidates() {
    candidateSelect.innerHTML = '<option value="">kandydat: auto</option>';
    const episodeId = getEpisodeId();
    if (!episodeId) return;
    try {
      const data = await Api.wanAudioCandidates(episodeId);
      for (const cand of (data.candidates || [])) {
        const opt = document.createElement('option');
        opt.value = cand.id;
        const status = cand.production_status === 'approved' ? '\u2713' : cand.production_status;
        opt.textContent = `${cand.id} — ${cand.title} [${status}]`;
        candidateSelect.appendChild(opt);
      }
    } catch (_) {  }
  }

  async function start() {
    const episodeId = getEpisodeId();
    if (!episodeId) { toast('Wybierz odcinek Rolki w pickerze u góry.', 'warn'); return; }
    const from = document.getElementById(`${idPrefix}-from`).value;
    const to = document.getElementById(`${idPrefix}-to`).value;
    if (phases.indexOf(from) > phases.indexOf(to)) {
      toast('Faza początkowa jest po końcowej.', 'warn');
      return;
    }
    setBusy(runButton, true, 'W toku…');
    statusSpan.innerHTML = statusTag('running');
    try {
      const job = await Api.wanAudioRunAll(episodeId, {
        candidate_id: candidateSelect.value || undefined,
        assembly: document.getElementById(`${idPrefix}-assembly`).value,
        from_phase: from,
        to_phase: to,
      });
      const finished = job.status !== 'running'
        ? job
        : await pollJobUntilDone(job.job_id, (j) => {
            statusSpan.innerHTML = statusTag(j.status);
            updateLogBox(log, j);
          });
      if (finished.status === 'done') {
        toast('Cały pipeline zakończony — rolka gotowa.', 'ok');
      } else {
        toastError(new Error(finished.error
          || 'Pipeline zatrzymany — log pokazuje, która faza padła.'));
      }
      refreshCandidates();
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(runButton, false);
    }
  }

  runButton.addEventListener('click', start);
  refreshCandidates();

  (async () => {
    const episodeId = getEpisodeId();
    if (!episodeId) return;
    const resumed = await resumeRunningPhaseJob('WALL', episodeId, (j) => {
      statusSpan.innerHTML = statusTag(j.status);
      updateLogBox(log, j);
    });
    if (resumed === null) return;
    setBusy(runButton, false);
    if (resumed.status === 'done') toast('Cały pipeline zakończony.', 'ok');
  })();

  return card;
}

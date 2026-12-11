(function () {
  const container = document.getElementById('panel-w3');

  let currentEpisodeId = null;
  let currentSource = 'pool';

  function render() {
    container.innerHTML = '';

    const sourceCard = makeCard('Źródło klatek');
    const sourceRow = document.createElement('div');
    sourceRow.className = 'field';
    sourceRow.innerHTML = `
      <label style="display:block;margin-bottom:2px">
        <input type="radio" name="w3-source" value="pool" ${currentSource === 'pool' ? 'checked' : ''}>
        Pula kultury (bez kosztu API)
      </label>
      <label style="display:block">
        <input type="radio" name="w3-source" value="gemini" ${currentSource === 'gemini' ? 'checked' : ''}>
        Gemini API (opis + generacja per scena)
      </label>`;
    sourceCard.appendChild(sourceRow);
    container.appendChild(sourceCard);
    sourceRow.querySelectorAll('input[name="w3-source"]').forEach((input) => {
      input.addEventListener('change', (e) => {
        currentSource = e.target.value;
        render();
      });
    });

    if (currentSource === 'pool') {
      renderPoolSection();
    } else {
      renderGeminiSection();
    }

    const galHeader = makeCard('Klatki');
    galHeader.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Podgląd per scena. "Regeneruj" liczy tylko tę jedną scenę '
        + '(reszta nietknięta) — z aktualnie wybranego źródła powyżej.',
    }));
    container.appendChild(galHeader);
    const gallery = document.createElement('div');
    gallery.id = 'w3-gallery';
    container.appendChild(gallery);
    renderGallery();
  }


  function renderPoolSection() {
    const setCard = makeCard('Pula klatek (bez API)');
    setCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Keyframe losowane z folderu kultury odcinka: '
        + 'keyframes/<kultura>/ (np. keyframes/slavic/). Wrzuc tam gotowe '
        + 'klatki .png. Backend dobiera je losowo per scena, bez powtorzen.',
    }));
    container.appendChild(setCard);

    const runCard = makeCard('W3 — Losowanie klatek z puli (9:16, 1 na scenę)');
    runCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Domyślnie: losuje klatki dla wszystkich zatwierdzonych '
        + 'kandydatów odcinka (każda scena inna klatka). Wybór kandydata '
        + 'zawęża do jednego.',
    }));
    const modeRow = document.createElement('div');
    modeRow.className = 'field';
    modeRow.innerHTML = `
      <label style="display:block;margin-bottom:4px">Tryb kadru</label>
      <label style="display:block;margin-bottom:2px">
        <input type="radio" name="w3-mode" value="single" checked>
        Jeden kadr na całą rolkę (spójne ujęcie starca)
      </label>
      <label style="display:block;margin-bottom:2px">
        <input type="radio" name="w3-mode" value="cards">
        Osobny kadr na hook i na CTA, wspólny na narrację
      </label>
      <label style="display:block">
        <input type="radio" name="w3-mode" value="per-scene">
        Losuj inną klatkę per scena
      </label>`;
    runCard.appendChild(modeRow);
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <select id="w3-candidate"><option value="">wszyscy zatwierdzeni</option></select>
      <button class="btn btn--primary" id="w3-run">Losuj klatki</button>
      <button class="btn btn--icon" id="w3-refresh" title="Odśwież">⟳</button>
      <span id="w3-run-status"></span>`;
    runCard.appendChild(runRow);
    const log = makeLogBox('w3-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const candidateSelect = document.getElementById('w3-candidate');
    const runButton = document.getElementById('w3-run');
    const statusSpan = document.getElementById('w3-run-status');

    refreshCandidateSelect(candidateSelect);

    async function attachToRunningW3() {
      if (!currentEpisodeId) return;
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('W3', currentEpisodeId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); statusSpan.innerHTML = ''; return; }
      handleJobOutcome(resumed, 'W3');
      setBusy(runButton, false);
    }
    attachToRunningW3();

    document.getElementById('w3-refresh').addEventListener('click', async () => {
      await refreshCandidateSelect(candidateSelect);
      await renderGallery();
    });

    function currentMode() {
      const sel = document.querySelector('input[name="w3-mode"]:checked');
      return { mode: (sel && sel.value) || 'single' };
    }

    runButton.addEventListener('click', () => {
      const params = { ...currentMode() };
      if (candidateSelect.value) params.candidate_id = candidateSelect.value;
      startRunPool(params, runButton, statusSpan, log);
    });
  }

  async function startRunPool(params, busyEl, statusSpan, log) {
    if (!currentEpisodeId) { toast('Wybierz odcinek Rolki w pickerze u góry.', 'warn'); return; }
    setBusy(busyEl, true, 'W toku…');
    statusSpan.innerHTML = statusTag('running');
    try {
      const job = await Api.wanAudioRunW3(currentEpisodeId, params);
      const finished = job.status !== 'running'
        ? job
        : await pollJobUntilDone(job.job_id, (j) => {
            statusSpan.innerHTML = statusTag(j.status);
            updateLogBox(log, j);
          });
      handleJobOutcome(finished, 'W3');
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(busyEl, false);
    }
  }


  function renderGeminiSection() {
    const setCard = makeCard('Ustawienia Google API');
    setCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Klucz z aistudio.google.com -> "Get API key". Zapisany '
        + 'klucz nigdy nie wraca do przeglądarki — pole poniżej pokazuje '
        + 'tylko czy jest ustawiony; wpisz nowy, żeby go zmienić.',
    }));
    const settingsRow = document.createElement('div');
    settingsRow.className = 'field';
    settingsRow.innerHTML = `
      <label style="display:block;margin-bottom:2px">Klucz API
        <span id="w3g-key-state" class="tag">?</span></label>
      <input type="password" id="w3g-api-key" placeholder="wklej klucz, żeby ustawić/zmienić"
             style="width:100%;margin-bottom:6px">
      <label style="display:block;margin-bottom:2px">Model</label>
      <input type="text" id="w3g-model" style="width:100%;margin-bottom:6px">
      <label style="display:block;margin-bottom:2px">Opóźnienie między scenami (s)</label>
      <input type="number" id="w3g-delay" min="0" step="1" style="width:120px">`;
    setCard.appendChild(settingsRow);
    const settingsBtnRow = document.createElement('div');
    settingsBtnRow.className = 'btn-row';
    settingsBtnRow.innerHTML = `
      <button class="btn" id="w3g-settings-save">Zapisz ustawienia</button>
      <span id="w3g-settings-status"></span>`;
    setCard.appendChild(settingsBtnRow);
    container.appendChild(setCard);

    loadGeminiSettings();
    document.getElementById('w3g-settings-save').addEventListener('click', saveGeminiSettings);

    const pickCard = makeCard('Zakres biegu');
    pickCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Domyślnie oba kroki liczą WSZYSTKICH zatwierdzonych '
        + 'kandydatów odcinka; wybór kandydata zawęża do jednego.',
    }));
    const pickRow = document.createElement('div');
    pickRow.className = 'btn-row';
    pickRow.innerHTML = `
      <select id="w3-candidate"><option value="">wszyscy zatwierdzeni</option></select>
      <button class="btn btn--icon" id="w3-refresh" title="Odśwież">⟳</button>`;
    pickCard.appendChild(pickRow);
    container.appendChild(pickCard);
    const candidateSelect = document.getElementById('w3-candidate');
    refreshCandidateSelect(candidateSelect);

    const w2Card = makeCard('Krok 1 — Opisy graficzne (W2)');
    w2Card.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Opis EN + wielkość kadru (shot) per scena, na bazie beatu '
        + 'i narracji. Uruchom przed krokiem 2 — bez opisu W3G się zatrzyma.',
    }));
    const w2RunRow = document.createElement('div');
    w2RunRow.className = 'btn-row';
    w2RunRow.innerHTML = `
      <button class="btn btn--primary" id="w2-run">Generuj opisy</button>
      <span id="w2-run-status"></span>`;
    w2Card.appendChild(w2RunRow);
    const w2Log = makeLogBox('w2-log');
    w2Card.appendChild(w2Log);
    container.appendChild(w2Card);

    const w2RunButton = document.getElementById('w2-run');
    const w2StatusSpan = document.getElementById('w2-run-status');

    async function attachToRunningW2() {
      if (!currentEpisodeId) return;
      setBusy(w2RunButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('W2', currentEpisodeId, (j) => {
        w2StatusSpan.innerHTML = statusTag(j.status);
        updateLogBox(w2Log, j);
      });
      if (resumed === null) { setBusy(w2RunButton, false); w2StatusSpan.innerHTML = ''; return; }
      handleJobOutcome(resumed, 'W2');
      setBusy(w2RunButton, false);
    }
    attachToRunningW2();

    w2RunButton.addEventListener('click', async () => {
      if (!currentEpisodeId) { toast('Wybierz odcinek Rolki w pickerze u góry.', 'warn'); return; }
      setBusy(w2RunButton, true, 'W toku…');
      w2StatusSpan.innerHTML = statusTag('running');
      const params = candidateSelect.value ? { candidate_id: candidateSelect.value } : {};
      try {
        const job = await Api.wanAudioRunW2(currentEpisodeId, params);
        const finished = job.status !== 'running'
          ? job
          : await pollJobUntilDone(job.job_id, (j) => {
              w2StatusSpan.innerHTML = statusTag(j.status);
              updateLogBox(w2Log, j);
            });
        handleJobOutcome(finished, 'W2');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(w2RunButton, false);
      }
    });

    const w3gCard = makeCard('Krok 2 — Generacja klatek (W3G, Gemini)');
    w3gCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: '1 keyframe na scenę, format 9:16. Liczy tylko sceny bez '
        + 'gotowego obrazu — regeneracja pojedynczej sceny w galerii niżej.',
    }));
    const w3gRunRow = document.createElement('div');
    w3gRunRow.className = 'btn-row';
    w3gRunRow.innerHTML = `
      <button class="btn btn--primary" id="w3g-run">Generuj klatki</button>
      <span id="w3g-run-status"></span>`;
    w3gCard.appendChild(w3gRunRow);
    const w3gLog = makeLogBox('w3g-log');
    w3gCard.appendChild(w3gLog);
    container.appendChild(w3gCard);

    const w3gRunButton = document.getElementById('w3g-run');
    const w3gStatusSpan = document.getElementById('w3g-run-status');

    async function attachToRunningW3G() {
      if (!currentEpisodeId) return;
      setBusy(w3gRunButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('W3G', currentEpisodeId, (j) => {
        w3gStatusSpan.innerHTML = statusTag(j.status);
        updateLogBox(w3gLog, j);
      });
      if (resumed === null) { setBusy(w3gRunButton, false); w3gStatusSpan.innerHTML = ''; return; }
      handleJobOutcome(resumed, 'W3G');
      setBusy(w3gRunButton, false);
    }
    attachToRunningW3G();

    document.getElementById('w3-refresh').addEventListener('click', async () => {
      await refreshCandidateSelect(candidateSelect);
      await renderGallery();
    });

    w3gRunButton.addEventListener('click', async () => {
      if (!currentEpisodeId) { toast('Wybierz odcinek Rolki w pickerze u góry.', 'warn'); return; }
      setBusy(w3gRunButton, true, 'W toku…');
      w3gStatusSpan.innerHTML = statusTag('running');
      const params = candidateSelect.value ? { candidate_id: candidateSelect.value } : {};
      try {
        const job = await Api.wanAudioRunW3Gemini(currentEpisodeId, params);
        const finished = job.status !== 'running'
          ? job
          : await pollJobUntilDone(job.job_id, (j) => {
              w3gStatusSpan.innerHTML = statusTag(j.status);
              updateLogBox(w3gLog, j);
            });
        handleJobOutcome(finished, 'W3G');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(w3gRunButton, false);
      }
    });
  }

  async function loadGeminiSettings() {
    const keyState = document.getElementById('w3g-key-state');
    const modelInput = document.getElementById('w3g-model');
    const delayInput = document.getElementById('w3g-delay');
    try {
      const s = await Api.wanAudioKeyframeSettingsGet();
      keyState.textContent = s.api_key_set ? 'ustawiony' : 'brak';
      modelInput.value = s.model || 'gemini-2.5-flash-image';
      delayInput.value = s.delay_s != null ? s.delay_s : 8;
    } catch (err) {
      keyState.textContent = '?';
    }
  }

  async function saveGeminiSettings() {
    const btn = document.getElementById('w3g-settings-save');
    const status = document.getElementById('w3g-settings-status');
    const apiKey = document.getElementById('w3g-api-key').value.trim();
    const model = document.getElementById('w3g-model').value.trim();
    const delay = document.getElementById('w3g-delay').value;
    setBusy(btn, true, 'Zapisuję…');
    try {
      await Api.wanAudioKeyframeSettingsSet({
        api_key: apiKey || undefined,
        model: model || undefined,
        delay_s: delay !== '' ? Number(delay) : undefined,
      });
      document.getElementById('w3g-api-key').value = '';
      status.textContent = 'Zapisano.';
      await loadGeminiSettings();
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(btn, false);
    }
  }


  async function refreshCandidateSelect(candidateSelect) {
    const previous = candidateSelect.value;
    candidateSelect.innerHTML = '<option value="">wszyscy zatwierdzeni</option>';
    if (!currentEpisodeId) return;
    try {
      const data = await Api.wanAudioCandidates(currentEpisodeId);
      for (const cand of (data.candidates || [])) {
        const opt = document.createElement('option');
        opt.value = cand.id;
        const status = cand.production_status === 'approved' ? '\u2713' : cand.production_status;
        opt.textContent = `${cand.id} — ${cand.title} [${status}]`;
        candidateSelect.appendChild(opt);
      }
      if (previous) candidateSelect.value = previous;
    } catch (_) {  }
  }

  async function renderGallery() {
    const gallery = document.getElementById('w3-gallery');
    if (!gallery) return;
    gallery.innerHTML = '';
    if (!currentEpisodeId) {
      gallery.innerHTML = '<div class="panel-empty">Wybierz odcinek Rolki w pickerze u góry.</div>';
      return;
    }
    let data;
    try {
      data = await Api.wanAudioCandidates(currentEpisodeId);
    } catch (err) {
      gallery.innerHTML = `<div class="panel-empty">${escapeHtml(err.message)}</div>`;
      return;
    }
    const withContent = (data.candidates || []).filter(c =>
      (c.scenes || []).some(s => s.has_keyframe || s.visual_description));
    if (!withContent.length) {
      gallery.innerHTML = '<div class="panel-empty">Brak keyframes ani opisów — uruchom '
        + (currentSource === 'pool' ? 'W3.' : 'krok 1 lub 2 powyżej.') + '</div>';
      return;
    }
    for (const cand of withContent) {
      const card = makeCard(`${cand.id} — ${cand.title}`);
      for (const scene of (cand.scenes || [])) {
        const row = document.createElement('div');
        row.className = 'field';
        const imgHtml = scene.has_keyframe
          ? `<img src="${Api.wanAudioKeyframeUrl(currentEpisodeId, cand.id, scene.id)}"
                  alt="${escapeHtml(scene.id)}"
                  style="max-width:220px;border-radius:6px;display:block;margin:4px 0;">`
          : '<em>brak obrazu</em>';
        const descHtml = (currentSource === 'gemini' && scene.visual_description)
          ? `<div class="field-hint">${escapeHtml(scene.visual_description)}</div>`
          : '';
        const regenLabel = currentSource === 'pool' ? 'Regeneruj' : 'Regeneruj klatkę';
        const regenBtn = `<button class="btn" data-cand="${escapeHtml(cand.id)}"
                    data-scene="${escapeHtml(scene.id)}" data-kind="frame">${regenLabel}</button>`;
        const regenDescBtn = currentSource === 'gemini'
          ? `<button class="btn" data-cand="${escapeHtml(cand.id)}"
                    data-scene="${escapeHtml(scene.id)}" data-kind="desc">Regeneruj opis</button>`
          : '';
        row.innerHTML = `
          <label>${escapeHtml(scene.id)} [${escapeHtml(scene.scene_intent)}]
            <span class="tag">${escapeHtml(scene.shot || '?')}</span></label>
          ${descHtml}
          ${imgHtml}
          <div class="btn-row">${regenDescBtn}${regenBtn}</div>`;
        card.appendChild(row);
      }
      card.addEventListener('click', async (e) => {
        const btn = e.target.closest('button[data-scene]');
        if (!btn) return;
        const params = { candidate_id: btn.dataset.cand, only_scene: btn.dataset.scene };
        if (currentSource === 'pool') {
          const statusSpan = document.getElementById('w3-run-status');
          const log = document.getElementById('w3-log');
          await startRunPool(params, btn, statusSpan, log);
        } else if (btn.dataset.kind === 'desc') {
          const statusSpan = document.getElementById('w2-run-status');
          const log = document.getElementById('w2-log');
          await runOneOff(() => Api.wanAudioRunW2(currentEpisodeId, params), btn, 'W2', statusSpan, log);
        } else {
          const statusSpan = document.getElementById('w3g-run-status');
          const log = document.getElementById('w3g-log');
          await runOneOff(() => Api.wanAudioRunW3Gemini(currentEpisodeId, params), btn, 'W3G', statusSpan, log);
        }
      });
      gallery.appendChild(card);
    }
  }

  async function runOneOff(startFn, busyEl, phaseLabel, statusSpan, log) {
    setBusy(busyEl, true, 'W toku…');
    if (statusSpan) statusSpan.innerHTML = statusTag('running');
    try {
      const job = await startFn();
      const finished = job.status !== 'running'
        ? job
        : await pollJobUntilDone(job.job_id, (j) => {
            if (statusSpan) statusSpan.innerHTML = statusTag(j.status);
            if (log) updateLogBox(log, j);
          });
      handleJobOutcome(finished, phaseLabel);
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(busyEl, false);
    }
  }

  function handleJobOutcome(job, phaseLabel) {
    if (job.status === 'done') {
      toast(`${phaseLabel} zakończone.`, 'ok');
      renderGallery();
    } else {
      toastError(new Error(job.error || `${phaseLabel} zakończone błędem — sprawdź log.`));
    }
  }

  registerPanel('w3', {
    onShow: (podcastId) => { currentEpisodeId = podcastId || null; render(); },
    onPodcastChange: (podcastId) => {
      currentEpisodeId = podcastId || null;
      if (container.classList.contains('panel--active')) render();
    },
  });
})();

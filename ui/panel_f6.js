(function () {
  const container = document.getElementById('panel-f6');
  let currentPodcastId = null;

  function mergeVideoGenSettings(base, override) {
    return { ...base, ...((override && override.video_gen) || {}) };
  }

  function resolveVideoBackend(override) {
    const asm = (override && override.assembly) || {};
    if (asm.video_backend !== undefined) return asm.video_backend;
    return asm.static_keyframe ? 'static' : 'wan';
  }

  async function render(podcastId) {
    currentPodcastId = podcastId;
    container.innerHTML = '';

    if (!podcastId) {
      container.innerHTML = '<div class="panel-empty">Wybierz odcinek w górnym pasku.</div>';
      return;
    }

    let override;
    try {
      override = await Api.configGet(podcastId);
    } catch (err) {
      toastError(err);
      return;
    }

    const currentBackend = resolveVideoBackend(override);

    const backendCard = makeCard(`Backend wideo — odcinek ${podcastId}`);
    const backendGrid = renderFieldGrid([
      { key: 'video_backend', label: 'video_backend', type: 'select', value: currentBackend,
        options: [
          { value: 'wan', label: 'wan (klipy WAN 2.2 i2v — ruch kamery+scena)' },
          { value: 'static', label: 'static (nieruchomy keyframe — F6 nieużywane)' },
        ],
        hint: 'To samo ustawienie widoczne w zakładce F7 — zmiana tutaj wpływa na obie zakładki.' },
    ]);
    backendCard.appendChild(backendGrid);
    const backendSaveRow = document.createElement('div');
    backendSaveRow.className = 'btn-row';
    backendSaveRow.innerHTML = `<button class="btn btn--primary" id="f6-backend-save">Zapisz dla tego odcinka</button>`;
    backendCard.appendChild(backendSaveRow);
    container.appendChild(backendCard);

    document.getElementById('f6-backend-save').addEventListener('click', async (e) => {
      const button = e.target;
      const values = readFieldGrid(backendGrid);
      setBusy(button, true, 'Zapisuję…');
      try {
        const fullOverride = {
          ...override,
          assembly: { ...(override.assembly || {}), video_backend: values.video_backend },
        };
        await Api.configSet(podcastId, fullOverride);
        toast('Zapisano video_backend dla tego odcinka. Przeładuj zakładkę, żeby zobaczyć właściwe parametry.', 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    if (currentBackend === 'static') {
      container.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty',
        textContent: 'video_backend="static" — F6 nie jest używane w tym trybie. F7 montuje nieruchomy keyframe bezpośrednio (zakładka F7 · Montaż).',
      }));
      return;
    }

    await renderWan(podcastId, override);
  }

  async function renderWan(podcastId, override) {
    let baseSettings, backends;
    try {
      [baseSettings, backends] = await Promise.all([
        Api.videoGenSettings(),
        Api.attentionBackends(),
      ]);
    } catch (err) {
      toastError(err);
      return;
    }

    const settings = mergeVideoGenSettings(baseSettings, override);

    const genCard = makeCard(`Parametry jakości WAN — odcinek ${podcastId}`);
    const genGrid = renderFieldGrid([
      { key: 'width', label: 'width', type: 'number', value: settings.width },
      { key: 'height', label: 'height', type: 'number', value: settings.height },
      { key: 'fps', label: 'fps', type: 'number', value: settings.fps },
      { key: 'steps', label: 'steps', type: 'number', value: settings.steps },
      { key: 'guidance', label: 'guidance', type: 'number', value: settings.guidance, step: '0.1' },
      { key: 'flow_shift', label: 'flow_shift', type: 'number', value: settings.flow_shift, step: '0.1' },
      { key: 'boundary_ratio', label: 'boundary_ratio', type: 'number', value: settings.boundary_ratio, step: '0.01' },
      { key: 'lean_blocks', label: 'lean_blocks', type: 'checkbox', value: settings.lean_blocks },
      { key: 'attention_backend', label: 'attention_backend', type: 'select', value: settings.attention_backend, options: backends },
      { key: 'cache_threshold', label: 'cache_threshold', type: 'number', value: settings.cache_threshold, step: '0.01',
        hint: '0 = wyłączony FirstBlockCache' },
      { key: 'seed', label: 'seed', type: 'number', value: settings.seed },
      { key: 'negative_prompt', label: 'negative_prompt', type: 'textarea', value: settings.negative_prompt },
    ]);
    genCard.appendChild(genGrid);

    const saveRow = document.createElement('div');
    saveRow.className = 'btn-row';
    saveRow.innerHTML = `<button class="btn btn--primary" id="f6-save">Zapisz dla tego odcinka</button>`;
    genCard.appendChild(saveRow);
    container.appendChild(genCard);

    document.getElementById('f6-save').addEventListener('click', async (e) => {
      const button = e.target;
      const values = readFieldGrid(genGrid);
      setBusy(button, true, 'Zapisuję…');
      try {
        const fullOverride = { ...override, video_gen: { ...(override.video_gen || {}), ...values } };
        await Api.configSet(podcastId, fullOverride);
        toast('Zapisano parametry F6 (WAN) dla tego odcinka.', 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    renderRunCard('wan', 'resume — pomiń już wygenerowane klipy',
      'Jeśli usunąłeś ręcznie clip+embedding dla fragmentu (po zmianie motion_prompt), resume sam dogeneruje brakujący embedding przez F5 i wygeneruje wideo.');
  }

  function renderRunCard(backendLabel, resumeLabel, resumeHint) {
    const runCard = makeCard('Uruchom F6');
    const resumeRow = document.createElement('div');
    resumeRow.className = 'checkbox-row';
    resumeRow.style.marginBottom = '10px';
    resumeRow.innerHTML = `
      <input type="checkbox" id="f6-resume">
      <label for="f6-resume">${escapeHtml(resumeLabel)}</label>
    `;
    runCard.appendChild(resumeRow);
    runCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint', style: 'margin-bottom:10px;',
      textContent: resumeHint,
    }));

    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f6-run">Run F6</button>
      <span id="f6-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f6-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const runButton = document.getElementById('f6-run');
    const statusSpan = document.getElementById('f6-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') toast('F6 zakończone.', 'ok');
      else toastError(new Error(job.error || 'F6 zakończone błędem — sprawdź log subprocesu.'));
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F6', currentPodcastId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    })();

    runButton.addEventListener('click', async (e) => {
      const button = e.target;
      const resume = document.getElementById('f6-resume').checked;
      setBusy(button, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const extra = { video_backend: backendLabel };
        if (resume) extra.resume = true;
        const job = await runPhaseAndPoll('F6', currentPodcastId, extra, (j) => {
          statusSpan.innerHTML = statusTag(j.status);
          updateLogBox(log, j);
        });
        handleJobOutcome(job);
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });
  }

  registerPanel('f6', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();
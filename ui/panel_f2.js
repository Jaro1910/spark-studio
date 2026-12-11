(function () {
  const container = document.getElementById('panel-f2');
  let currentPodcastId = null;

  function mergeSettings(base, override) {
    return { ...base, ...((override && override.image_gen) || {}) };
  }

  async function render(podcastId) {
    currentPodcastId = podcastId;
    container.innerHTML = '';

    if (!podcastId) {
      container.innerHTML = '<div class="panel-empty">Wybierz odcinek w górnym pasku.</div>';
      return;
    }

    let baseSettings, override, slots;
    try {
      [baseSettings, override, slots] = await Promise.all([
        Api.keyframeSettings(),
        Api.configGet(podcastId),
        Api.keyframeManualSlots(),
      ]);
    } catch (err) {
      toastError(err);
      return;
    }

    const settings = mergeSettings(baseSettings, override);

    const genCard = makeCard(`Parametry generacji — odcinek ${podcastId}`);
    const genGrid = renderFieldGrid([
      { key: 'steps', label: 'steps', type: 'number', value: settings.steps },
      { key: 'cfg_scale', label: 'cfg_scale', type: 'number', value: settings.cfg_scale, step: '0.1' },
      { key: 'sample_method', label: 'sample_method', type: 'text', value: settings.sample_method },
      { key: 'hires_scale', label: 'hires_scale', type: 'number', value: settings.hires_scale, step: '0.1' },
      { key: 'seed', label: 'seed', type: 'number', value: settings.seed },
      { key: 'width', label: 'width', type: 'number', value: settings.width },
      { key: 'height', label: 'height', type: 'number', value: settings.height },
      { key: 'flow_shift', label: 'flow_shift', type: 'number', value: settings.flow_shift },
    ]);
    genCard.appendChild(genGrid);

    const saveRow = document.createElement('div');
    saveRow.className = 'btn-row';
    saveRow.innerHTML = `<button class="btn btn--primary" id="f2-save">Zapisz dla tego odcinka</button>`;
    genCard.appendChild(saveRow);
    container.appendChild(genCard);

    document.getElementById('f2-save').addEventListener('click', async (e) => {
      const button = e.target;
      const values = readFieldGrid(genGrid);
      setBusy(button, true, 'Zapisuję…');
      try {
        const fullOverride = { ...override, image_gen: { ...(override.image_gen || {}), ...values } };
        await Api.configSet(podcastId, fullOverride);
        toast('Zapisano parametry generacji dla tego odcinka.', 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    const bypassCard = makeCard('Bypass per-postać (kopiuje z src/{slot}.png zamiast generować)');
    const slotGrid = document.createElement('div');
    slotGrid.className = 'slot-grid';
    for (const slot of slots) {
      const card = document.createElement('div');
      card.className = `slot-card ${slot.available ? '' : 'slot-card--unavailable'}`;
      card.innerHTML = `
        <div class="checkbox-row" style="justify-content:center; margin-bottom:6px;">
          <input type="checkbox" id="f2-slot-${slot.key}" ${slot.available ? '' : 'disabled'}>
          <label for="f2-slot-${slot.key}">${escapeHtml(slot.key)}</label>
        </div>
        <div class="slot-card__key">${escapeHtml(slot.filename)}</div>
        <div class="field-hint">${slot.available ? 'dostępny w src/' : 'brak pliku w src/'}</div>
      `;
      slotGrid.appendChild(card);
    }
    bypassCard.appendChild(slotGrid);
    const bypassHint = document.createElement('div');
    bypassHint.className = 'field-hint';
    bypassHint.style.marginTop = '10px';
    bypassHint.textContent = 'Zaznaczone sloty są kopiowane z src/ przy NAJBLIŻSZYM uruchomieniu F2 — to nie jest trwałe ustawienie, dotyczy tylko jednego przebiegu poniżej.';
    bypassCard.appendChild(bypassHint);
    container.appendChild(bypassCard);

    const runCard = makeCard('Uruchom F2');
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f2-run">Run F2</button>
      <span id="f2-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f2-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const runButton = document.getElementById('f2-run');
    const statusSpan = document.getElementById('f2-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') toast('F2 zakończone.', 'ok');
      else toastError(new Error(job.error || 'F2 zakończone błędem — sprawdź log subprocesu.'));
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F2', currentPodcastId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    })();

    document.getElementById('f2-run').addEventListener('click', async (e) => {
      const button = e.target;
      const overrideKeys = slots
        .filter(s => s.available && document.getElementById(`f2-slot-${s.key}`).checked)
        .map(s => s.key);

      setBusy(button, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const extra = overrideKeys.length ? { override_keys: overrideKeys } : {};
        const job = await runPhaseAndPoll('F2', currentPodcastId, extra, (j) => {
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

  registerPanel('f2', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();